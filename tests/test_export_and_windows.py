import copy
import io
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import helpers
from docx import Document
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fake_openai import GOOD_KEY, FakeOpenAI, reply_text
from minutes import engine_setup, export
from minutes.ai import keys
from minutes.ai.client import OpenAIClient
from minutes.meetings import Meetings
from minutes.minutes_store import MinutesStore
from minutes.settings import Settings
from minutes.ui.generate_dialog import GenerateDialog
from minutes.ui.review_dialog import ReviewDialog

HOSTILE = '<img src="file:///c:/secret.png"> {{title}} \x07'


def content():
    item = {"id": "1", "accepted": False, "origin": "ai", "edited": False, "flags": [], "time": "A1 00:00:01", "source": None, "quote": "q"}
    return {"summary": "A summary " + HOSTILE, "topics": [{"id": "t", "title": "Budget", "summary": "Discussed."}],
            "decisions": [{**item, "text": "Approve budget", "supported": True}, {**item, "id": "2", "text": "Buy a yacht", "supported": False}],
            "actions": [{**item, "id": "3", "what": "Send drawings", "who": "Jordan", "due": "Friday", "supported": True}],
            "questions": [], "checks": [{"id": "c", "text": "Figure", "reason": "unclear"}]}


def docx_text(path):
    d = Document(str(path))
    body = "\n".join(p.text for p in d.paragraphs)
    cells = "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    header = "\n".join(p.text for s in d.sections for p in s.header.paragraphs)
    return body, cells, header


class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = export.templates_folder(self.root)
        self.meeting = {"title": "Board <b>one</b>", "type": "BOARD", "created": "2026-12-13T09:00", "details": {"agenda": "Budget\nSite"}}

    def tearDown(self):
        self.temp.cleanup()

    def test_a_draft_is_marked_and_an_unsupported_item_is_never_a_decision(self):
        model = export.document_model(self.meeting, content(), None)
        self.assertEqual(model["decisions"], ["Approve budget (not yet accepted)"])
        self.assertEqual(model["unsupported"], ["Decision: Buy a yacht"])
        out = self.root / "m.docx"
        export.to_docx(model, self.folder / export.DOCX_TEMPLATE, out)
        body, cells, header = docx_text(out)
        self.assertIn("DRAFT", header)
        self.assertIn("Minutes: Board <b>one</b>", body)
        self.assertIn("Not supported: check", body)
        self.assertLess(body.index("Decisions"), body.index("Approve budget"))
        self.assertGreater(body.index("Buy a yacht"), body.index("Not supported: check"))
        self.assertIn("Jordan", cells)
        self.assertIn("Not stated", cells)
        self.assertNotIn("{{decisions}}", body)
        self.assertIn("{{title}}", body, "a mark inside meeting text is left as text, never filled")
        page = export.fill_html(model, (self.folder / export.HTML_TEMPLATE).read_text(encoding="utf-8"))
        self.assertIn("&lt;img", page)
        self.assertNotIn("<img", page)

    def test_approved_minutes_have_no_draft_mark_and_no_checks(self):
        model = export.document_model(self.meeting, content(), {"by": "Sam", "utc": "2026-12-13T00:00:00+00:00"})
        self.assertEqual((model["unsupported"], model["checks"]), ([], []))
        out = self.root / "m.docx"
        export.to_docx(model, self.folder / export.DOCX_TEMPLATE, out)
        body, _, header = docx_text(out)
        self.assertNotIn("DRAFT", header + body)
        self.assertIn("Approved by Sam", body)

    def test_pdf_is_written_and_the_customer_template_is_kept(self):
        template = self.folder / export.HTML_TEMPLATE
        template.write_text("<h1>Our company {{title}}</h1>{{decisions}}", encoding="utf-8")
        export.templates_folder(self.root)
        self.assertIn("Our company", template.read_text(encoding="utf-8"))
        out = self.root / "m.pdf"
        export.to_pdf(export.document_model(self.meeting, content(), None), template, out)
        self.assertEqual(out.read_bytes()[:5], b"%PDF-")
        export.reset_templates(self.root)
        self.assertNotIn("Our company", template.read_text(encoding="utf-8"))
        self.assertEqual(len(list(self.folder.glob("minutes_template.old-*"))), 2)

    def test_pdf_text_is_black_even_when_windows_is_in_dark_mode(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtPdf import QPdfDocument
        export.templates_folder(self.root)
        template = self.folder / export.HTML_TEMPLATE
        before = self.app.palette()
        dark = QPalette(before)
        dark.setColor(QPalette.ColorRole.Text, QColor("white"))
        self.app.setPalette(dark)
        try:
            out = self.root / "dark.pdf"
            export.to_pdf(export.document_model(self.meeting, content(), {"by": "Sam", "utc": "2026-12-13T00:00:00+00:00"}), template, out)
        finally:
            self.app.setPalette(before)
        pdf = QPdfDocument()
        pdf.load(str(out))
        page = pdf.render(0, QSize(600, 850))
        black = 0
        for y in range(0, page.height(), 2):
            for x in range(0, page.width(), 2):
                c = page.pixelColor(x, y)
                black += c.alpha() > 128 and max(c.red(), c.green(), c.blue()) < 90      # the blue headings do not count
        pdf.close()
        self.assertGreater(black, 200, "the body text is missing or is not black")


class WindowsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.meeting = Meetings(self.root).add("Weekly team", "TEAM")
        helpers.add_audio(self.root, self.meeting["id"], [(1000, "We agreed to order the new pump this week.")])
        helpers.add_note(self.root, self.meeting["id"], "Sam to phone the supplier")
        Settings(self.root).save(model="text-model-new")
        self.fake = FakeOpenAI(lambda body: reply_text({"summary": "Pump.", "topics": [], "checks": [], "questions": [],
                                                        "decisions": [{"text": "Order the pump", "quote": "agreed to order the new pump", "time": "A1 00:00:01"}],
                                                        "actions": [{"what": "Phone supplier", "who": "Sam", "due": "Not stated",
                                                                     "quote": "Sam to phone the supplier", "time": "N1 00:00:01"}]}))
        self.patch = patch.object(keys, "get_key", return_value=(GOOD_KEY, "a test"))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.fake.close()
        self.temp.cleanup()

    def pump(self, until, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if until():
                return True
            time.sleep(0.02)
        return False

    def test_nothing_is_sent_without_agreement_then_minutes_are_written_checked_and_exported(self):
        dialog = GenerateDialog(self.root, self.meeting["id"], client_factory=lambda key: OpenAIClient(key, base_url=self.fake.url, timeout=10))
        self.assertIn("order the new pump", dialog.preview.toPlainText())
        self.assertFalse(dialog.generate_btn.isEnabled())
        dialog.start()
        dialog.agree.setChecked(True)
        dialog.replacements.setPlainText("Sam = Person A")
        self.assertFalse(dialog.agree.isChecked(), "a changed text needs agreement again")
        self.assertEqual(self.fake.requests, [])
        self.assertNotIn("Sam", dialog.preview.toPlainText().split("PART 1")[1])
        Settings(self.root).save(replacements="")
        dialog.replacements.setPlainText("")
        dialog.agree.setChecked(True)
        dialog.generate_btn.click()
        self.assertTrue(self.pump(lambda: dialog.draft_id is not None), dialog.status.text())

        window = ReviewDialog(self.root, self.meeting["id"], actor=lambda: "Sam")
        window.ask = lambda *a: True
        self.assertEqual(window.tables["decisions"].rowCount(), 1)
        window.tabs.setCurrentIndex(2)
        window.tables["decisions"].selectRow(0)
        window.row_selected()
        self.assertIn("order the new pump", window.context.toPlainText())
        window.approve()
        self.assertIn("not accepted yet", window.status.text())
        window.tables["decisions"].item(0, 0).setCheckState(Qt.CheckState.Checked)
        window.tables["actions"].item(0, 1).setText("Phone the supplier today")
        self.pump(lambda: False, 0.2)
        stored = MinutesStore(self.root, self.meeting["id"]).work(window.draft_id)["content"]
        self.assertTrue(stored["decisions"][0]["accepted"])
        self.assertEqual(stored["actions"][0]["what"], "Phone the supplier today")
        self.assertTrue(stored["actions"][0]["edited"])
        window.accept_all()
        window.approve()
        self.assertIn("Approved", window.status.text())
        window.export_to("docx", self.root / "out.docx")
        window.export_to("pdf", self.root / "out.pdf")
        body, cells, header = docx_text(self.root / "out.docx")
        self.assertIn("Order the pump", body)
        self.assertNotIn("DRAFT", header)
        window.tabs.setCurrentIndex(3)
        window.add_item()
        self.assertEqual(window.tables["actions"].rowCount(), 2)
        window.close()

    def test_the_stale_warning_appears_when_the_transcript_grows(self):
        dialog = GenerateDialog(self.root, self.meeting["id"], client_factory=lambda key: OpenAIClient(key, base_url=self.fake.url, timeout=10))
        dialog.agree.setChecked(True)
        dialog.generate_btn.click()
        self.assertTrue(self.pump(lambda: dialog.draft_id is not None), dialog.status.text())
        helpers.add_note(self.root, self.meeting["id"], "A later note about the roof")
        window = ReviewDialog(self.root, self.meeting["id"])
        self.assertIn("have changed since", window.info.text())


class EngineDownloadTest(unittest.TestCase):
    def test_only_the_expected_file_is_used_and_nothing_escapes_the_folder(self):
        import hashlib
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("Release/whisper-cli.exe", b"program")
            z.writestr("../../evil.dll", b"x")
            z.writestr("Release/readme.txt", b"no")
        data = buffer.getvalue()
        item = {"name": "e.zip", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "url": "https://example.invalid/e.zip"}

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = engine_setup.fetch(item, root / "d", opener=lambda request, timeout: Reply(data))
            binary = engine_setup.unpack(path, root / "w")
            self.assertEqual(binary.read_bytes(), b"program")
            self.assertEqual(sorted(p.name for p in (root / "w").iterdir()), ["evil.dll", "whisper-cli.exe"])
            self.assertFalse((root.parent / "evil.dll").exists())
            path.unlink()
            with self.assertRaises(engine_setup.EngineSetupError):
                engine_setup.fetch(item, root / "d", opener=lambda request, timeout: Reply(data[:-1] + b"!"))
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
