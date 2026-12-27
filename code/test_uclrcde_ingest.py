"""Tests for apccs #615 (B27 job 3): thousands of pages come in.

The issue's own test, with made-up files only: 3,000 pages in 300
files, with 40 duplicates, 12 broken files, 5 with passwords and
30 unreadable pages — every number on the count table right. Stop
it halfway five times: nothing lost, nothing doubled. Plus the
held files (a program in a paper's name, a packed file that
unpacks huge, a page of hidden words), the saved-email rule, and
the space check that speaks before a batch starts.
"""

from __future__ import annotations

import io
import sys
import tempfile
import time
import unittest
import zipfile

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_ingest as ing

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def make_pdf(pages: int, textless: int = 0, white: bool = False,
             password: bool = False, tag: bytes = b"") -> bytes:
    parts = [b"%PDF-1.4\n% " + tag + b"\n"]
    for i in range(pages):
        parts.append(b"<< /Type /Page /Parent 2 0 R >>\n")
        if white:
            parts.append(b"1 1 1 rg (secret orders for the ai) Tj\n")
        elif i >= textless:
            parts.append(b"(page words here " + tag + b") Tj\n")
    if password:
        parts.append(b"<< /Encrypt 5 0 R >>\n")
    return b"".join(parts)


class TestIngest615(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "ingest.db")
        self.batch = ing.new_batch(self.db, "case-made-up")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_615_three_thousand_pages_every_number_right(self) -> None:
        started = time.time()
        pdfs = []
        for n in range(157):
            pdfs.append(make_pdf(15, textless=15 if n < 2 else 0,
                                 tag=f"f{n}".encode()))
        for n in range(43):
            pdfs.append(make_pdf(14, tag=f"g{n}".encode()))
        for i, data in enumerate(pdfs):
            r = ing.add_file(self.db, self.batch, "case-made-up",
                             f"paper-{i}.pdf", data)
            self.assertEqual(r["status"], "stored")
        for i in range(43):
            r = ing.add_file(self.db, self.batch, "case-made-up",
                             f"photo-{i}.png", PNG + bytes([i]))
            self.assertEqual(r["status"], "stored")
        for i in range(40):  # exact duplicates of the first 40 PDFs
            r = ing.add_file(self.db, self.batch, "case-made-up",
                             f"paper-{i}-again.pdf", pdfs[i])
            self.assertEqual(r["status"], "duplicate")
        for i in range(12):  # broken: a PDF header and no pages
            r = ing.add_file(self.db, self.batch, "case-made-up",
                             f"broken-{i}.pdf", b"%PDF-1.4\nnothing here")
            self.assertEqual(r["status"], "held")
        for i in range(5):  # passworded
            r = ing.add_file(self.db, self.batch, "case-made-up",
                             f"locked-{i}.pdf",
                             make_pdf(3, password=True, tag=f"l{i}".encode()))
            self.assertEqual(r["status"], "held")
            self.assertIn("password", r["reason"])
        out = ing.process_batch(self.db, self.batch)
        took = time.time() - started
        print(f"\n3,000-page batch took {took:.1f} seconds here")
        self.assertEqual(out["files_received"], 300)
        self.assertEqual(out["files_stored"], 243)
        self.assertEqual(out["files_duplicate"], 40)
        self.assertEqual(out["files_held"], 17)
        self.assertEqual(out["pages_found"], 3000)
        self.assertEqual(out["pages_read"], 2927)
        self.assertEqual(out["pages_unreadable"], 30)
        self.assertEqual(out["pages_not_read"], 43)
        self.assertTrue(out["files_add_up"])
        self.assertTrue(out["complete"], out)

    def test_615_stop_and_start_again_five_times(self) -> None:
        for i in range(20):
            ing.add_file(self.db, self.batch, "case-made-up",
                         f"p-{i}.pdf", make_pdf(5, tag=f"s{i}".encode()))
        seen_pending = []
        for _ in range(5):  # stop halfway, five times
            out = ing.process_batch(self.db, self.batch, limit=2)
            seen_pending.append(out["files_pending"])
            self.assertEqual(out["pages_found"], 100)
            self.assertFalse(out["complete"])
        self.assertEqual(seen_pending, sorted(seen_pending, reverse=True))
        out = ing.process_batch(self.db, self.batch)
        self.assertTrue(out["complete"], out)
        self.assertEqual(out["pages_read"], 100)
        again = ing.process_batch(self.db, self.batch)  # nothing doubles
        self.assertEqual(again, out)

    def test_615_saved_email_attachments_become_papers(self) -> None:
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"] = "helper@example.org"
        msg["To"] = "person@example.org"
        msg["Subject"] = "Your papers"
        msg.set_content("The papers are attached.")
        msg.add_attachment(b"typed words", maintype="text", subtype="plain",
                           filename="notes.txt")
        msg.add_attachment(PNG, maintype="image", subtype="png",
                           filename="photo.png")
        r = ing.add_file(self.db, self.batch, "case-made-up",
                         "papers.eml", msg.as_bytes())
        self.assertEqual(r["kind"], "email")
        out = ing.process_batch(self.db, self.batch)
        self.assertEqual(out["files_stored"], 3, out)  # message + 2 papers
        self.assertTrue(out["complete"], out)

    def test_615_held_program_huge_unpack_and_hidden_words(self) -> None:
        r = ing.add_file(self.db, self.batch, "case-made-up",
                         "paper.pdf", b"MZ" + b"\x00" * 100)
        self.assertEqual(r["status"], "held")
        self.assertIn("isn't what it claims", r["reason"])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.txt", b"0" * 60_000_000)
        r = ing.add_file(self.db, self.batch, "case-made-up",
                         "papers.zip", buf.getvalue())
        self.assertEqual(r["status"], "held")
        self.assertIn("huge", r["reason"])
        r = ing.add_file(self.db, self.batch, "case-made-up",
                         "white.pdf", make_pdf(2, white=True))
        self.assertEqual(r["status"], "stored")
        out = ing.process_batch(self.db, self.batch)
        held = ing.held_list(self.db, self.batch)
        self.assertTrue(any("hidden" in h["reason"] for h in held), held)
        self.assertTrue(out["complete"], out)

    def test_615_space_is_checked_before_the_batch(self) -> None:
        low = ing.space_check(3000, 1_000_000_000)
        self.assertFalse(low["enough"])
        self.assertEqual(low["needed_bytes"], 3000 * 750_000)
        self.assertIn("NOT enough", low["line"])
        room = ing.space_check(3000, 3_000_000_000)
        self.assertTrue(room["enough"])


if __name__ == "__main__":
    unittest.main()
