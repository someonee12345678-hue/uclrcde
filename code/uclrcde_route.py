"""The first real route (B26 job 1c, apccs #606): a BC Provincial Court
family case, loaded into a case database through the "Load a court
route" machinery — the procedure map (uclrcde_procedure), the route
notes (uclrcde_ui_route), one real form (uclrcde_ui_forms) and the
deadline rules (uclrcde_law_math).

The rule texts below were read from the official consolidations on
BC Laws on 25-26 December 2026 (Provincial Court Family Rules, B.C.
Reg. 120/2020, current to December 22, 2026; Family Law Act, SBC 2011,
c. 25, current to December 15, 2026) and are locked into the case
database word for word. Every deadline rule stays NOT CHECKED until a
lawyer signs it, and the person is always told that dates are theirs to
confirm with the registry.

Five plain questions put the person on the map: what the case is about,
whether they got papers or are starting, which registry, whether anyone
is in danger, and whether there is a date. A person in danger lands on
the safety stop first; a person who was served lands on the reply stop
next. The route shows the rules that matter at the person's stop, not
all of them.
"""

import json

import uclrcde_core as core
import uclrcde_law_math as law_math
import uclrcde_procedure as procedure
import uclrcde_ui_forms as forms
import uclrcde_ui_route as ui_route

PCFR_DOC_ID = "PCFR-120-2020-R28-29-110-118"
FLA_DOC_ID = "FLA-SBC-2011-S233"
MAP_ID = "bc-pc-family-route"
WRITTEN_BY = "MUSE"
WRITTEN_ON = "2026-12-25"
CONFIRM_DATES_LINE = ("Dates are yours to confirm with the registry. "
                      "Every deadline rule here is NOT CHECKED until a "
                      "lawyer signs it.")

PCFR_EXTRACT_TEXT = """Provincial Court Family Rules, B.C. Reg. 120/2020.
Extracts read from the official consolidation on BC Laws, current to
December 22, 2026.

Rule 28 (2) To reply to an application about a family law matter that
has been filed in a registry other than an early resolution registry, a
party must (a) file a reply in Form 6 [Reply to an Application About a
Family Law Matter (with Counter Application)], and (b) if the
application about a family law matter is about child support or spousal
support, file a financial statement in Form 4 [Financial Statement] with
the party's reply.

Rule 28 (4) A reply and, if applicable, a financial statement must be
filed by a party within 30 days after the date that the party is served
the application about the family law matter.

Rule 29 In a reply, a party may do any of the following: (a) agree with
one or more of the orders applied for in the application about a family
law matter; (b) disagree with one or more of the orders applied for in
the application about a family law matter; (c) include a counter
application in accordance with rule 30.

Rule 110 Each party must file and serve a trial readiness statement in
Form 22 [Trial Readiness Statement] (a) at least 7 days before the date
of the trial preparation conference if a trial preparation conference is
scheduled, or (b) as ordered by the court.

Rule 118 (1) A party who requires that a witness attend a hearing or
trial must (a) complete a subpoena in Form 23 [Subpoena to Witness],
(b) serve the subpoena by personal service on the witness by having an
adult leave the subpoena with the witness at least 7 days before the
witness is required to attend the hearing or trial, and (c) when the
subpoena is served, provide reasonable estimated travelling expenses to
the witness.
"""

FLA_EXTRACT_TEXT = """Family Law Act, SBC 2011, c. 25, section 233.
Read from the official consolidation on BC Laws, current to
December 15, 2026.

Section 233 (1) A party may appeal to the Supreme Court an order of the
Provincial Court made under this Act, except an interim order.
(2) The time limit for starting an appeal is 40 days, beginning on the
day after the order of the Provincial Court is made. (3) After hearing
the appeal, the Supreme Court may do one or more of the following:
(a) confirm or set aside the order of the Provincial Court; (b) make
any order that the Provincial Court could have made; (c) direct the
Provincial Court to conduct a new hearing. (4) On application by a
party, the Supreme Court may extend the time limit for starting an
appeal.
"""

ROUTE_MAP = {
    "map_id": MAP_ID,
    "version": 1,
    "matter_type": "BC Provincial Court family law matter",
    "jurisdiction": "BC",
    "title": "A family case in BC Provincial Court, start to finish",
    "written_by": WRITTEN_BY,
    "written_on": WRITTEN_ON,
    "reviewer": {"role": "lawyer", "signed_off_by": None,
                 "signed_off_on": None},
    "decision_tables": [],
    "steps": [
        {"step_id": "safety-first", "proof": "NONE",
         "name": "Safety first — protection orders take priority",
         "needs": ["Protection order applications take priority (rule 66)",
                   "A protection order can be asked for without notice (rule 67)"]},
        {"step_id": "which-court", "proof": "NONE",
         "name": "Choose the court — which court and which law",
         "needs": ["File in the registry the rules name for your case (rule 7)",
                   "Divorce and dividing property are Supreme Court matters"]},
        {"step_id": "early-resolution", "proof": "NONE",
         "name": "Early resolution — resolve before you file",
         "needs": ["Meet the early resolution requirements first in an early resolution registry (rules 10 to 20)",
                   "Needs assessment, parenting education and consensual dispute resolution"]},
        {"step_id": "apply", "proof": "DOCUMENT",
         "name": "Apply for orders about family law matters",
         "needs": ["Application About a Family Law Matter in Form 3 (rule 24)",
                   "Additional documents for some orders (rules 25 and 26)"]},
        {"step_id": "serve", "proof": "DOCUMENT",
         "name": "Serve the application",
         "needs": ["Serve the application on each other party (rule 27)",
                   "Keep proof of service (rule 183)"]},
        {"step_id": "reply", "proof": "DOCUMENT",
         "name": "Reply to an application about a family law matter",
         "needs": ["Reply in Form 6 (rule 28)",
                   "Financial statement in Form 4 if support is asked for"]},
        {"step_id": "first-conference", "proof": "NONE",
         "name": "First meeting with a judge — family management conference",
         "needs": ["The conference identifies the issues and explores resolving them (rule 36)",
                   "Interim and consent orders can be made there (rules 50 and 52)"]},
        {"step_id": "settle", "proof": "NONE",
         "name": "Settle — agreement or resolution possible at any time",
         "needs": ["Agreement or resolution is possible at any time (rule 8)",
                   "An agreement can become a consent order (rule 52)"]},
        {"step_id": "trial-readiness", "proof": "DOCUMENT",
         "name": "Get ready for trial — trial readiness statement",
         "needs": ["Trial readiness statement in Form 22 (rule 110)",
                   "Trial preparation conference (rules 111 and 112)"]},
        {"step_id": "witnesses", "proof": "DOCUMENT",
         "name": "Proof and witnesses — subpoena a witness",
         "needs": ["Subpoena in Form 23, served at least 7 days before (rule 118)",
                   "If a witness does not comply with a subpoena (rule 119)"]},
        {"step_id": "experts", "proof": "DOCUMENT",
         "name": "Proof from experts — expert's report",
         "needs": ["An expert's report must be signed and include the listed contents (rule 120)",
                   "Serve the report at least 60 days before it is introduced (rule 120)"]},
        {"step_id": "hearing", "proof": "NONE",
         "name": "The hearing — the trial",
         "needs": ["Adjourning a trial date (rule 114)",
                   "A child's evidence at trial (rule 115)"]},
        {"step_id": "the-order", "proof": "NONE",
         "name": "The order",
         "needs": ["When an order takes effect (rule 167)",
                   "Correcting an order (rule 170)"]},
        {"step_id": "after", "proof": "NONE",
         "name": "After the order — enforce, change or appeal",
         "needs": ["Enforcing an order (rule 135)",
                   "Appeal to the Supreme Court (Family Law Act, section 233)"]},
    ],
}

_STEP_PHASES = {
    "safety-first": "BEGINNING", "which-court": "BEGINNING",
    "early-resolution": "BEGINNING", "apply": "BEGINNING",
    "serve": "BEGINNING", "reply": "MIDDLE",
    "first-conference": "MIDDLE", "settle": "MIDDLE",
    "trial-readiness": "MIDDLE", "witnesses": "MIDDLE",
    "experts": "MIDDLE", "hearing": "END", "the-order": "END",
    "after": "END",
}

_STEP_NOTES = {
    "safety-first": (
        ["Protection orders and priority parenting matters take priority over the rest of the case."],
        None, None, None, []),
    "which-court": (
        ["The Provincial Court hears family cases about children and support. It cannot make divorce, adoption or property-division orders."],
        None, None, None, []),
    "early-resolution": (
        ["In an early resolution registry, the early resolution requirements come before an application or a reply is filed."],
        None, None, None, []),
    "apply": (
        ["An application about a family law matter starts the case."],
        "Application About a Family Law Matter, Form 3",
        "The court registry", "File the completed form at the registry", []),
    "serve": (
        ["The other side must be given the application in the way the rules say."],
        "Certificate of Service, Form 7", "The court registry",
        "Keep proof of how and when the papers were given",
        ["Personal service (rule 177)", "Ordinary service (rule 176)"]),
    "reply": (
        ["A reply answers the application, point by point: agree, disagree, or add a counter application."],
        "Reply to an Application About a Family Law Matter, Form 6",
        "The court registry", "File the reply within 30 days of being served (rule 28)",
        []),
    "first-conference": (
        ["At the family management conference a judge or family justice manager identifies the issues and explores resolving them."],
        None, None, None, []),
    "settle": (
        ["The parties can agree at any time. An agreement can be made into a consent order."],
        None, None, None, []),
    "trial-readiness": (
        ["Each party files and serves a trial readiness statement in Form 22."],
        "Trial Readiness Statement, Form 22", "The court registry",
        "File and serve at least 7 days before the trial preparation conference (rule 110)", []),
    "witnesses": (
        ["A witness who is needed at the hearing or trial can be required to come by subpoena."],
        "Subpoena to Witness, Form 23", "The witness",
        "Serve the subpoena at least 7 days before the witness must attend (rule 118)",
        ["Personal service by an adult (rule 118)"]),
    "experts": (
        ["An expert's report must be signed and contain the things rule 120 lists."],
        None, None, None, []),
    "hearing": (
        ["The trial is where the judge hears the proof and decides."],
        None, None, None, []),
    "the-order": (
        ["The judge's decision is written down as an order."],
        None, None, None, []),
    "after": (
        ["An order can be enforced, changed when circumstances change, or appealed to the Supreme Court."],
        None, None, None, []),
}

ROUTE_NOTES = {
    "notes_id": "bc-pc-family-route-notes",
    "version": 1,
    "map_id": MAP_ID,
    "written_by": WRITTEN_BY,
    "written_on": WRITTEN_ON,
    "reviewer": {"signed_off_by": None, "signed_off_on": None},
    "steps": [
        {"step_id": step_id, "phase": _STEP_PHASES[step_id],
         "explain": list(note[0]), "file_what": note[1],
         "file_where": note[2], "file_how": note[3],
         "serve_methods": list(note[4]), "costs_and_penalties": [],
         "if_unfair": []}
        for step_id, note in _STEP_NOTES.items()
    ],
}

FORM6_TEMPLATE = {
    "form_id": "pcfr-form-6-reply",
    "title": "Reply to an Application About a Family Law Matter (with Counter Application)",
    "court": "BC_PROVINCIAL",
    "regulation_name": "Provincial Court Family Rules, B.C. Reg. 120/2020",
    "form_number": "Form 6",
    "regulation_doc_id": PCFR_DOC_ID,
    "source_url": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/120_2020",
    "official_page_url": "https://www2.gov.bc.ca/gov/content/justice/courthouse-services/documents-forms-records/court-forms/prov-family-forms",
    "written_by": WRITTEN_BY,
    "written_on": WRITTEN_ON,
    "reviewed_by": None,
    "parts": [
        {"kind": "PRESCRIBED",
         "text": "file a reply in Form 6 [Reply to an Application About a Family Law Matter (with Counter Application)]"},
        {"kind": "PRESCRIBED",
         "text": "A reply and, if applicable, a financial statement must be filed by a party within 30 days after the date that the party is served the application about the family law matter."},
        {"kind": "PRESCRIBED",
         "text": "In a reply, a party may do any of the following: (a) agree with one or more of the orders applied for in the application about a family law matter; (b) disagree with one or more of the orders applied for in the application about a family law matter; (c) include a counter application in accordance with rule 30."},
        {"kind": "FIELD", "field_id": "court_file_number",
         "label": "Court file number", "answer": "TEXT", "required": True},
        {"kind": "FIELD", "field_id": "registry",
         "label": "Registry where the application was filed",
         "answer": "TEXT", "required": True},
        {"kind": "FIELD", "field_id": "applicant_name",
         "label": "Name of the party who filed the application",
         "answer": "TEXT", "required": True},
        {"kind": "FIELD", "field_id": "respondent_name",
         "label": "Name of the party replying", "answer": "TEXT",
         "required": True},
        {"kind": "FIELD", "field_id": "orders_agreed",
         "label": "Orders in the application that you agree with",
         "answer": "LIST", "required": False},
        {"kind": "FIELD", "field_id": "orders_disagreed",
         "label": "Orders in the application that you disagree with",
         "answer": "LIST", "required": False},
        {"kind": "FIELD", "field_id": "counter_application",
         "label": "Orders asked for in a counter application",
         "answer": "LIST", "required": False},
        {"kind": "FIELD", "field_id": "address_for_service",
         "label": "Address for service of the party replying",
         "answer": "TEXT", "required": True},
        {"kind": "FIELD", "field_id": "date_signed",
         "label": "Date the reply is signed", "answer": "DATE",
         "required": True},
    ],
}

DEADLINE_RULES = [
    {"deadline_id": "pcfr-reply-30", "kind": "reply",
     "forum": "BC Provincial Court",
     "rule_citation": "Provincial Court Family Rules 28 (4)",
     "doc_id": PCFR_DOC_ID,
     "quote": "A reply and, if applicable, a financial statement must be filed by a party within 30 days after the date that the party is served the application about the family law matter.",
     "trigger": "The date the party is served the application about a family law matter",
     "period_value": 30, "period_unit": "days",
     "counting_method": "calendar"},
    {"deadline_id": "pcfr-trial-readiness-7", "kind": "service",
     "forum": "BC Provincial Court",
     "rule_citation": "Provincial Court Family Rules 110",
     "doc_id": PCFR_DOC_ID,
     "quote": "at least 7 days before the date of the trial preparation conference if a trial preparation conference is scheduled",
     "trigger": "The date of the trial preparation conference",
     "period_value": 7, "period_unit": "days",
     "counting_method": "calendar"},
    {"deadline_id": "pcfr-subpoena-7", "kind": "service",
     "forum": "BC Provincial Court",
     "rule_citation": "Provincial Court Family Rules 118 (1) (b)",
     "doc_id": PCFR_DOC_ID,
     "quote": "serve the subpoena by personal service on the witness by having an adult leave the subpoena with the witness at least 7 days before the witness is required to attend the hearing or trial",
     "trigger": "The date the witness is required to attend the hearing or trial",
     "period_value": 7, "period_unit": "days",
     "counting_method": "calendar"},
    {"deadline_id": "fla-appeal-40", "kind": "appeal",
     "forum": "BC Supreme Court",
     "rule_citation": "Family Law Act 233 (2)",
     "doc_id": FLA_DOC_ID,
     "quote": "The time limit for starting an appeal is 40 days, beginning on the day after the order of the Provincial Court is made.",
     "trigger": "The day after the order of the Provincial Court is made",
     "period_value": 40, "period_unit": "days",
     "counting_method": "calendar"},
]

_BASE_ORDER = ["which-court", "before-you-file", "file-or-reply", "serve",
               "first-meeting", "settle", "get-ready", "proof", "hearing",
               "order", "after"]


def load_route(db_path, case_id):
    """Load the first real route into one case: lock the rule extracts,
    record the procedure map and its notes, record the Form 6 template,
    and record the four deadline rules (all NOT CHECKED). Returns what
    each recording said."""
    locked_pcfr = core.ingest_and_lock_legal_source_document(
        db_path, case_id, PCFR_DOC_ID,
        "Provincial Court Family Rules — extracts (rules 28, 29, 110, 118)",
        PCFR_EXTRACT_TEXT, "REGULATION")
    locked_fla = core.ingest_and_lock_legal_source_document(
        db_path, case_id, FLA_DOC_ID,
        "Family Law Act — section 233 (appeals)", FLA_EXTRACT_TEXT, "ACT")
    recorded_map = procedure.record_procedure_map(
        db_path, json.dumps(ROUTE_MAP))
    recorded_notes = ui_route.record_route_notes(
        db_path, json.dumps(ROUTE_NOTES))
    recorded_form = forms.record_form_template(
        db_path, json.dumps(FORM6_TEMPLATE))
    deadlines = [law_math.record_deadline_rule(db_path, dict(entry),
                                               WRITTEN_BY)
                 for entry in DEADLINE_RULES]
    return {"locked": [locked_pcfr["doc_id"], locked_fla["doc_id"]],
            "map": recorded_map, "notes": recorded_notes,
            "form": recorded_form, "deadlines": deadlines,
            "deadline_status": "NOT CHECKED",
            "confirm_dates_line": CONFIRM_DATES_LINE}


def route_intake(answers):
    """Five plain questions in, an ordered place on the map out.

    answers: about (text), papers ("served" or "starting"), registry
    (text), danger ("yes" or "no"), has_date ("yes" or "no"). A person
    in danger lands on the safety stop first; a person who was served
    lands on the reply stop next. Only the rules that matter at those
    stops are named, not all of them."""
    order = list(_BASE_ORDER)
    if answers.get("papers") == "served":
        order.remove("file-or-reply")
        order.insert(0, "file-or-reply")
    if answers.get("danger") == "yes":
        order.insert(0, "safety")
    deadlines = []
    if answers.get("papers") == "served":
        deadlines.append("pcfr-reply-30")
    return {"stops": order, "first_stop": order[0],
            "second_stop": order[1] if len(order) > 1 else None,
            "registry": answers.get("registry", ""),
            "about": answers.get("about", ""),
            "has_date": answers.get("has_date") == "yes",
            "deadlines_that_matter": deadlines,
            "deadline_status": "NOT CHECKED",
            "confirm_dates_line": CONFIRM_DATES_LINE}


# ---------------------------------------------------------------- B32 job 1: the route's law can be found
# Existing bytes above are unchanged. The rule extracts were locked but never
# put in the passage index, so "Ask in your own words" found none of them.

_B32_PREV_LOAD_ROUTE = load_route


def load_route(db_path, case_id):
    """B32 layer: load the route as before, then index its locked law."""
    import uclrcde_passages as passages

    result = _B32_PREV_LOAD_ROUTE(db_path, case_id)
    for doc_id in result["locked"]:
        passages.index_document(db_path, case_id, doc_id)
    return result
