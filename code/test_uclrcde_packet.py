"""Offline OP-1 tests with invented cases, documents, messages and rules."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import uclrcde_case_spine as spine
import uclrcde_core as core
import uclrcde_mcp as mcp
import uclrcde_oracle_engine as oracle
import uclrcde_packet as packet
import uclrcde_sources as sources


CASE = "MATTER-SYNTH-0001"
OTHER = "MATTER-SYNTH-0002"
UNKNOWN = "MATTER-SYNTH-0003"
RULE = "RULE-SYNTH-OP1"
QUESTION = "Which excerpts describe the made-up deposit?"
NEED_DATE = "2099-09-10"


class UclrcdeBatchOP1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: P = O -> lantern", flush=True)

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="uclrcde_op1_")
        self.addCleanup(scratch.cleanup)
        self.db = Path(scratch.name) / "op1.sqlite3"
        for case_id, role in ((CASE, "APPLICANT"), (OTHER, "RESPONDENT")):
            core.init_uclrcde_db_and_register_matter(
                self.db, case_id, "Made-up deposit case", "BC", "Small Claims", role
            )

    def assert_status(self, result, status):
        self.assertEqual(result["status"], status, result)
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)
        return result

    def add_rule(self, rule_id=RULE, date_basis="TIME_OF_NEED"):
        doc_id = "LAW-" + rule_id
        source_url = "https://law.example.invalid/op1"
        core.ingest_and_lock_legal_source_document(
            self.db, CASE, doc_id, "Made-up rule", "The made-up form has a space for the deposit.", "PUBLIC_LAW"
        )
        sources.record_law_section_dates(self.db, doc_id, "1", "2099-01-01", None, source_url, "Jane Roe")
        oracle.register_rule_version(self.db, rule_id, doc_id, "1", "synthetic first version", date_basis, "Jane Roe")
        return source_url

    def add_spine_document(self, doc_id, kind, when, text, *, doc_date=None):
        title = "Made-up " + kind
        core.ingest_and_lock_legal_source_document(self.db, CASE, doc_id, title, text, "OWN_CASE")
        spine.add_timeline_row(self.db, CASE, {
            "event_date": when, "date_certainty": "exact", "doc_date": doc_date or when,
            "source_ref": f"{doc_id} para 1", "verbatim_quote": text, "doc_type": kind,
            "parties": ["respondent", "Jane Roe"], "threads": ["TH-01"], "significance": "Made-up deposit.",
            "links": [],
        })

    def section(self, result, heading):
        section = next(section for section in result["sections"] if section["heading"] == heading)
        return result["packet_text"][section["start"]:section["end"]].split("\n", 1)[1]

    def build_packet(self, case_id=CASE):
        return packet.build_case_packet(self.db, case_id, QUESTION, [RULE], NEED_DATE)

    def mcp_request(self, method, params, *, ip="127.0.0.1", headers=None):
        return mcp.handle_uclrcde_mcp_request(self.db, {
            "method": "POST", "path": "/mcp", "client_ip": ip,
            "body": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        }, headers or {}, "synthetic-op1", rate_state={})

    def memory_request(self, arguments, **transport):
        return self.mcp_request("tools/call", {"name": "case_memory", "arguments": arguments}, **transport)

    def db_dump(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return list(conn.iterdump())

    def test_op1_01_sorts_four_messages_and_keeps_corrected_facts(self):
        original = "The applicant paid the made-up deposit on 2099-08-01."
        replacement = "Actually, the applicant paid the made-up deposit on 2099-08-02."
        texts = [original, replacement, "More coming. The next message is on its way.", QUESTION]
        classes = ["NEW_FACT", "CORRECTION", "MORE_COMING", "QUESTION"]
        sorted_messages = []
        for message, classification in zip(texts, classes):
            sorted_messages.append(self.assert_status(packet.sort_incoming_message(self.db, CASE, message), classification))
            ready = packet.ready_to_answer(self.db, CASE)
            self.assertEqual(ready["ready"], classification != "MORE_COMING", ready)
            self.assertEqual(ready["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(sorted_messages[1]["replaces_fact_id"], sorted_messages[0]["fact_id"])
        with closing(sqlite3.connect(self.db)) as conn:
            for message, result in zip(texts, sorted_messages):
                sealed = conn.execute("SELECT case_id, raw_text, sha256, locked_at FROM source_documents WHERE doc_id = ?",
                                      (result["doc_id"],)).fetchone()
                self.assertTrue(result["received_at"])
                self.assertEqual(sealed, (CASE, message, hashlib.sha256(message.encode()).hexdigest(), result["received_at"]))
            facts = conn.execute("SELECT text, source_ref FROM intake_facts ORDER BY fact_id").fetchall()
        self.assertEqual(facts, [(text, result["doc_id"] + " message") for text, result in zip(texts[:2], sorted_messages)])

    def test_op1_01_refuses_bad_input_and_never_guesses(self):
        for case_id, message, choice in ((CASE, "  ", None), (UNKNOWN, QUESTION, None), (CASE, QUESTION, "WAIT")):
            self.assert_status(packet.sort_incoming_message(self.db, case_id, message, choice), "REFUSED")
        text = "Actually, what happened to the made-up deposit?"
        unsure = self.assert_status(packet.sort_incoming_message(self.db, CASE, text), "UNSURE")
        self.assertEqual(unsure["choices"], ["CORRECTION", "QUESTION"])
        self.assertEqual(packet.ready_to_answer(self.db, CASE)["unsorted_message_ids"], [unsure["message_id"]])
        self.assert_status(packet.sort_incoming_message(self.db, CASE, text, "NEW_FACT"), "REFUSED")
        settled = self.assert_status(packet.sort_incoming_message(
            self.db, CASE, {"text": text, "message_id": unsure["message_id"]}, "QUESTION"
        ), "QUESTION")
        self.assertEqual(settled["doc_id"], unsure["doc_id"])
        self.assertTrue(packet.ready_to_answer(self.db, CASE)["ready"])
        for fact in ("The made-up receipt is blue.", "The made-up file is in a box."):
            self.assert_status(packet.sort_incoming_message(self.db, CASE, fact), "NEW_FACT")
        correction = self.assert_status(packet.sort_incoming_message(self.db, CASE, "Correction: the box is empty."), "UNSURE")
        self.assertEqual(len(correction["earlier_fact_ids"]), 2)
        self.assertFalse(packet.ready_to_answer(self.db, CASE)["ready"])

    def test_op1_02_fixed_sections_and_sorted_index(self):
        spine.add_thread(self.db, CASE, "TH-01", "claim", "The made-up deposit")
        order = ("Small Claims. Court file number: FILE-SYNTH-2002. Order filed on September 10, 2099. "
                 "The made-up order records $40 under section 4.1. Deadline: 2099-09-20.")
        pleading = "The respondent filed the made-up pleading on 2099-08-01."
        self.add_spine_document("DOC-SYNTH-ORDER", "order", "2099-09-10", order)
        self.add_spine_document("DOC-SYNTH-FORM", "pleading", "2099-08-01", pleading)
        self.assert_status(packet.sort_incoming_message(self.db, CASE, QUESTION), "QUESTION")
        result = self.assert_status(packet.case_summary(self.db, CASE), "OK")
        sections = result["sections"]
        self.assertEqual(list(sections), ["Court and file", "Parties", "Orders made", "Next deadlines", "Documents filed",
                                          "Facts in time order", "Open questions", "Missing information"])
        self.assertEqual(sections["Parties"], ["applicant", "respondent"])
        self.assertEqual(result["thread_ids"], ["TH-01"])
        for document, text, title, when in zip(sections["Documents filed"], (pleading, order),
                                               ("Made-up pleading", "Made-up order"), ("2099-08-01", "September 10, 2099")):
            self.assertEqual((document["title"], document["date"], document["sha256"]),
                             (title, when, hashlib.sha256(text.encode()).hexdigest()))
            self.assertEqual(document["date_source"]["doc_id"], document["doc_id"])
        self.assertEqual([item["doc_id"] for item in sections["Documents filed"]], ["DOC-SYNTH-FORM", "DOC-SYNTH-ORDER"])
        self.assertEqual([field["value"] for field in sections["Next deadlines"]], ["2099-09-20"])
        exact = sections["Orders made"][0]["exact_fields"]
        fields = [(sections["Court and file"]["file_number"], "FILE-SYNTH-2002"), (exact["amounts"][0], "$40"),
                  (exact["section_numbers"][0], "4.1"), (sections["Next deadlines"][-1], "2099-09-20")]
        for field, value in fields:
            self.assertEqual((field["status"], field["doc_id"], field["value"]), ("VERIFIED", "DOC-SYNTH-ORDER", value))
            self.assertTrue(sources.verify_quote_in_locked_document(self.db, field["doc_id"], field["quote"])["verified"])
        self.assertEqual(sections["Open questions"][0]["quote"], QUESTION)

    def test_op1_02_unverified_field_and_unknown_case(self):
        spine.add_thread(self.db, CASE, "TH-01", "issue", "The made-up deposit")
        text = "The made-up order was filed on 2099-08-01."
        self.add_spine_document("DOC-SYNTH-ORDER", "order", "2099-08-01", text, doc_date="2099-08-02")
        summary = self.assert_status(packet.case_summary(self.db, CASE), "OK")["sections"]
        date = summary["Documents filed"][0]["date_source"]
        self.assertEqual(date, {"status": "NOT VERIFIED", "value": "NOT VERIFIED", "doc_id": "DOC-SYNTH-ORDER", "quote": None})
        self.assertEqual(summary["Court and file"]["file_number"]["value"], "NOT RECORDED")
        self.assert_status(packet.case_summary(self.db, UNKNOWN), "REFUSED")

    def test_op1_03_layout_order_and_stable_hash(self):
        source_url = self.add_rule()
        later = "A made-up payment was counted on 2099-09-02."
        earlier = "A made-up payment was received on 1 September 2099."
        for fact in (later, earlier):
            self.assert_status(packet.sort_incoming_message(self.db, CASE, fact), "NEW_FACT")
        built = self.assert_status(self.build_packet(), "READY")
        self.assertEqual(built, self.build_packet())
        text = built["packet_text"]
        self.assertEqual(built["packet_sha256"], hashlib.sha256(text.encode()).hexdigest())
        headings = ["Rules", "Case summary", "Case memory", "Facts in time order", "Sources", "Rules restated", "Question"]
        self.assertEqual([section["heading"] for section in built["sections"]], headings)
        previous_end = 0
        for section, heading in zip(built["sections"], headings):
            self.assertIn(text[previous_end:section["start"]], ("", "\n\n"))
            self.assertTrue(text[section["start"]:section["end"]].startswith(f"## {heading}\n"))
            previous_end = section["end"]
        self.assertEqual(previous_end, len(text))
        self.assertTrue(text.splitlines()[-1].endswith(f'"{QUESTION}"'))
        restated = self.section(built, "Rules restated").splitlines()
        self.assertEqual(len(restated), 1)
        self.assertTrue(restated[0].startswith(RULE + " — "))
        self.assertIn(source_url, self.section(built, "Sources"))
        parsed = oracle.parse_unit_packet(text)
        self.assertEqual((parsed["status"], parsed["question"]), ("OK", QUESTION), parsed)
        self.assertEqual([unit["ladder"] for unit in parsed["units"]], ["LAW", "FACT", "FACT"])
        self.assertEqual([unit["verbatim_text"] for unit in parsed["units"][1:]], [earlier, later])
        law = built["units"][0]
        acks = "\n".join(f'ACK {u["id"]} :: Tier={u["tier"]} :: Weight={u["weight"]} :: First6="{u["first6"]}"'
                         for u in built["units"])
        reply = (
            f"## 1. Manifest Receipt\n{acks}\n"
            "## 2. Controlling Authority & Facts (Tier 1 & Tier 2)\n"
            f'The rule says "{law["verbatim_text"]}" [{law["id"]}, {law["source_ref"]}, {law["tier"]}, {law["weight"]}].\n'
            "## 3. Subordinate Context (Tier 3)\nNone applicable.\n"
            "## 4. Conflicts & Missing Proof\n[CHECK: missing from packet]\n"
            "## 5. Hypothesis Test Result\nNone applicable.\n=== END OF ANALYSIS ===\n"
        )
        self.assert_status(packet.check_oracle_reply(self.db, built, reply), "ACCEPTED")
        self.assert_status(packet.check_oracle_reply(self.db, built, reply.replace(law["verbatim_text"], "A made-up quote")), "REJECTED")

    def test_op1_03_refuses_unsorted_or_empty(self):
        self.add_rule()
        self.assert_status(packet.build_case_packet(self.db, CASE, " ", [RULE], NEED_DATE), "REFUSED")
        private = packet.build_case_packet(self.db, CASE, "What did person@example.com write?", [RULE], NEED_DATE)
        self.assert_status(private, "REFUSED")
        self.assertNotIn("person@example.com", str(private))
        for rule_ids in ([], ["RULE-SYNTH-MISSING"]):
            answer = self.assert_status(packet.build_case_packet(self.db, CASE, QUESTION, rule_ids, NEED_DATE), "CAN'T ANSWER")
            self.assertTrue(answer["reason"])
        application_rule = "RULE-SYNTH-APPLICATION"
        self.add_rule(application_rule, "TIME_OF_APPLICATION")
        unavailable = self.assert_status(packet.build_case_packet(self.db, CASE, QUESTION, [application_rule], NEED_DATE),
                                         "CAN'T ANSWER")
        self.assertIn("O2_DATE_MISSING", unavailable["rules_missing"][0]["reason"])
        built = self.assert_status(self.build_packet(), "READY")
        self.assert_status(packet.sort_incoming_message(self.db, CASE, "Wait. More coming."), "MORE_COMING")
        self.assert_status(self.build_packet(), "REFUSED")
        self.assert_status(packet.check_oracle_reply(self.db, built, "Made-up reply"), "REFUSED")
        self.assert_status(packet.check_oracle_reply(self.db, {**built, "case_id": OTHER}, "Made-up reply"), "REFUSED")

    def test_op1_04_memory_is_checked_and_always_injected(self):
        self.add_rule()
        first = packet.sort_incoming_message(self.db, CASE, "The made-up envelope is blue.")
        second = packet.sort_incoming_message(self.db, CASE, "The made-up receipt is green.")
        wrong = "The made-up receipt is torn."
        store_fact = oracle.add_intake_fact

        def store_mismatched_quote(db_path, intake_id, fact):
            return store_fact(db_path, intake_id, {**fact, "text": wrong})

        with patch.object(oracle, "add_intake_fact", side_effect=store_mismatched_quote):
            broken = packet.sort_incoming_message(self.db, CASE, "The made-up receipt is folded.")
        built = self.assert_status(self.build_packet(), "READY")
        actual = json.loads(self.section(built, "Case memory"))
        self.assertEqual([item["fact_id"] for item in actual], [first["fact_id"], second["fact_id"]])
        self.assertTrue(all(item["status"] == "SUPPORTED" and item["doc_id"] and item["added_at"] for item in actual))
        self.assertNotIn(wrong, built["packet_text"])
        memory = self.assert_status(packet.consolidate_case_memory(self.db, CASE), "OK")
        self.assertEqual([(item["fact_id"], item["status"]) for item in memory["history"]], [(broken["fact_id"], "UNSUPPORTED")])
        corrected = self.assert_status(packet.sort_incoming_message(self.db, CASE, {
            "text": "Correction: the made-up envelope is orange.", "replaces_fact_id": first["fact_id"],
        }), "CORRECTION")
        turn = self.assert_status(packet.case_memory_for_turn(self.db, CASE), "OK")
        self.assertEqual([item["fact_id"] for item in turn["items"]], [second["fact_id"], corrected["fact_id"]])
        self.assertIn((first["fact_id"], "SUPERSEDED"), [(item["fact_id"], item["status"]) for item in turn["history"]])

    def test_op1_04_refuses_ai_reply_memory_and_switch_off(self):
        self.assert_status(packet.consolidate_case_memory(self.db, UNKNOWN), "REFUSED")
        with self.assertRaises(TypeError):
            packet.case_memory_for_turn(self.db, CASE, enabled=False)
        with self.assertRaises(TypeError):
            packet.build_case_packet(self.db, CASE, QUESTION, [RULE], NEED_DATE, enabled=False)
        packet.sort_incoming_message(self.db, CASE, "The made-up file is closed.")
        ai_id = "DOC-SYNTH-AI-REPLY"
        ai_reply = "The made-up AI supplied an unsupported sentence."
        core.ingest_and_lock_legal_source_document(self.db, CASE, ai_id, "Made-up AI reply", ai_reply, "AI_REPLY")
        intake = oracle.start_fact_intake(self.db, CASE, [QUESTION])["intake_id"]
        oracle.add_intake_fact(self.db, intake, {"text": ai_reply, "event_date": "", "date_certainty": "unknown",
                                                "source_ref": ai_id + " message", "parties": []})
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO op1_message_sorts (doc_id, classification) VALUES (?, ?)", (ai_id, "NEW_FACT"))
        self.assert_status(packet.case_memory_for_turn(self.db, CASE), "REFUSED")

    def test_op1_05_profile_and_case_isolation(self):
        self.add_rule()
        values = {"language": "en", "reading_level": "grade 8", "text_size": 18, "device": "phone", "answer_format": "checklist"}
        for key, value in values.items():
            self.assert_status(packet.set_profile_value(self.db, key, value), "OK")
        self.assertEqual(self.assert_status(packet.profile(self.db), "OK")["values"], values)
        first, second = "The first made-up deposit was returned.", "The second made-up deposit was missing."
        packet.sort_incoming_message(self.db, CASE, first)
        second_message = packet.sort_incoming_message(self.db, OTHER, second)
        for case_id, own, other in ((CASE, first, second), (OTHER, second, first)):
            built = self.assert_status(self.build_packet(case_id), "READY")
            self.assertIn(own, self.section(built, "Case memory"))
            self.assertNotIn(other, built["packet_text"])
        # An incorrectly registered rule ID must not make a private message into public authority.
        private_doc = second_message["doc_id"]
        sources.record_law_section_dates(self.db, private_doc, "1", "2099-01-01", None,
                                        "https://law.example.invalid/private", "Jane Roe")
        oracle.register_rule_version(self.db, "RULE-SYNTH-PRIVATE", private_doc, "1", "test", "TIME_OF_NEED", "Jane Roe")
        built = self.assert_status(packet.build_case_packet(self.db, CASE, QUESTION, [RULE, "RULE-SYNTH-PRIVATE"], NEED_DATE), "READY")
        self.assertNotIn(second, built["packet_text"])
        before = self.db_dump()
        tools = self.mcp_request("tools/list", {})["body"]["result"]["tools"]
        self.assertTrue(next(tool for tool in tools if tool["name"] == "case_memory")["annotations"]["readOnlyHint"])
        for case_id, own, other in ((CASE, first, second), (OTHER, second, first)):
            response = self.memory_request({"case_id": case_id})
            self.assertEqual(response["headers"]["Cache-Control"], "no-store")
            data = self.assert_status(response["body"]["result"]["structuredContent"], "OK")
            self.assertEqual([(item["fact"], item["status"]) for item in data["items"]], [(own, "SUPPORTED")])
            self.assertNotIn(other, json.dumps(response))
        self.assertEqual(self.db_dump(), before)

    def test_op1_05_refuses_case_facts_in_profile_and_mcp_writes(self):
        for key, value in (("case_id", CASE), ("language", "person@example.com"), ("device", "2099-09-10"),
                           ("text_size", "$40"), ("answer_format", "FILE-SYNTH-2002"),
                           ("reading_level", "The made-up deposit was lost")):
            self.assert_status(packet.set_profile_value(self.db, key, value), "REFUSED")
        self.assertEqual(packet.profile(self.db)["values"], {})
        packet.sort_incoming_message(self.db, CASE, "The made-up message is private.")
        before = self.db_dump()
        for result in (self.memory_request({"case_id": CASE, "fact": "Made-up modification"}),
                       self.memory_request({"case_id": CASE}, ip="192.0.2.1"), self.memory_request({"case_id": UNKNOWN})):
            self.assert_status(result["body"]["result"]["structuredContent"], "REJECTED")
            self.assertNotIn("The made-up message is private.", json.dumps(result))
        denied = self.memory_request({"case_id": CASE}, headers={"Origin": "https://example.invalid"})
        self.assertEqual(denied["http_status"], 403)
        self.assertEqual(self.db_dump(), before)


class UclrcdeBatchB25LabelTests(unittest.TestCase):
    """B25 job 1: VERIFIED means a locked document shows it. A person's own typed claim says STATED BY YOU."""

    CLAIM = "The other side never fixed the made-up fence."

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 label -> stated, not verified", flush=True)

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="uclrcde_b25_")
        self.addCleanup(scratch.cleanup)
        self.db = Path(scratch.name) / "b25.sqlite3"
        core.init_uclrcde_db_and_register_matter(self.db, CASE, "Made-up fence case", "BC", "Small Claims", "APPLICANT")

    def facts(self):
        return packet.case_summary(self.db, CASE)["sections"]["Facts in time order"]

    def test_b25_3a_typed_claim_is_never_called_verified(self):
        packet.sort_incoming_message(self.db, CASE, self.CLAIM + " I noticed on 2099-01-05.", "NEW_FACT")
        text = json.dumps(self.facts())
        self.assertIn(packet.STATED_BY_PERSON, text)
        self.assertNotIn("VERIFIED", text)

    def test_b25_3b_document_fact_is_still_verified(self):
        text = "The made-up fence was repaired on 2099-01-06."
        core.ingest_and_lock_legal_source_document(self.db, CASE, "DOC-SYNTH-1", "Made-up invoice", text, "OWN_CASE")
        spine.add_thread(self.db, CASE, "TH-01", "issue", "The made-up fence")
        spine.add_timeline_row(self.db, CASE, {
            "event_date": "2099-01-06", "date_certainty": "exact", "doc_date": "2099-01-06", "source_ref": "DOC-SYNTH-1 para 1",
            "verbatim_quote": text, "doc_type": "email", "parties": ["respondent"], "threads": ["TH-01"],
            "significance": "Made-up repair.", "links": []})
        self.assertEqual([item["fact"]["status"] for item in self.facts()], ["VERIFIED"])

    def test_b25_3c_the_chatbot_is_told_who_said_it(self):
        import uclrcde_ui as ui

        packet.sort_incoming_message(self.db, CASE, self.CLAIM, "NEW_FACT")
        core.ingest_and_lock_legal_source_document(self.db, CASE, "RULE-SYNTH-1", "Made-up rule",
                                                   "A defendant must file a reply within 14 days.", "MADE_UP")
        ask = lambda op, **data: ui._workspace({"db_path": self.db}, {"op": op, "case_id": CASE, **data})
        preview = ask("preview", revision=ask("prepare")["revision"], question="How long?", phrases=["must file a reply"])["preview"]
        confirmed = preview.split("CONFIRMED CASE", 1)[1]
        self.assertIn(self.CLAIM, confirmed)
        self.assertIn(packet.STATED_BY_PERSON, confirmed)
        self.assertNotIn('"VERIFIED"', confirmed)


if __name__ == "__main__":
    unittest.main()
