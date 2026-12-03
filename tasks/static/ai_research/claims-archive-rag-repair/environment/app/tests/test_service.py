"""End-to-end runs of ingest, ask and table with stand-in models."""

import dataclasses
import functools
import json
import tempfile
import unittest
from pathlib import Path

from claims_archive import cli, config
from claims_archive.answer.answer import run_ask
from claims_archive.index import Index
from claims_archive.ingest.ocr import OcrJob, run_ocr
from claims_archive.ingest.pipeline import run_ingest

from . import fixtures
from .stubs import EchoAnswerer, FixedOcr, HashEmbedder


def settings(workers=1):
    cfg = config.load(config.DEFAULT_PATH)
    return dataclasses.replace(
        cfg, ingest=dataclasses.replace(cfg.ingest, ocr_workers=workers)
    )


OCR = functools.partial(FixedOcr, fixtures.FORM_WORDS)


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.archive = fixtures.build_archive(cls.root / "archive")
        cls.cfg = settings()
        cls.index_dir = cls.root / "index"
        cls.summary = run_ingest(
            cls.cfg,
            cls.archive,
            cls.index_dir,
            embedder=HashEmbedder(),
            ocr_factory=OCR,
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def write_jsonl(self, name, records):
        path = self.root / name
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def test_ingest_summary(self):
        self.assertEqual(self.summary["documents"], 3)
        self.assertEqual(self.summary["pages"], 3)
        self.assertEqual(self.summary["page_sources"], {"scan": 1, "text": 2})
        self.assertGreaterEqual(self.summary["tables"], 1)

    def test_scanned_page_text_comes_from_ocr(self):
        index = Index(self.index_dir)
        self.assertIn("Inspector Whitcombe", index.page_text(fixtures.FORM, 1))

    def test_invoice_table_is_indexed(self):
        tables = Index(self.index_dir).tables_on(fixtures.INVOICE, 1)
        self.assertEqual(len(tables), 1)
        cells = [[c.text for c in row] for row in tables[0].rows]
        self.assertEqual(cells[0], ["Description", "Qty", "Unit price", "Amount"])
        self.assertEqual(cells[1:], [list(line) for line in fixtures.INVOICE_LINES])

    def test_ask(self):
        queries = self.write_jsonl(
            "questions.jsonl",
            [
                {
                    "id": "q_reserve",
                    "question": "What reserve is held on claim CL-31-00912?",
                    "answer_type": "money",
                },
                {
                    "id": "q_serial",
                    "question": "Which serial was inspected by Whitcombe?",
                    "answer_type": "id",
                },
            ],
        )
        out = self.root / "answers.jsonl"
        answerer = EchoAnswerer()
        stats = run_ask(
            self.cfg,
            self.index_dir,
            queries,
            out,
            embedder=HashEmbedder(),
            answerer=answerer,
        )
        self.assertEqual(stats["answers"], 2)
        lines = [json.loads(line) for line in out.read_text().splitlines()]
        self.assertEqual([r["id"] for r in lines], ["q_reserve", "q_serial"])
        for record in lines:
            self.assertEqual(
                set(record), {"id", "value", "unit", "type", "evidence", "abstain"}
            )
            self.assertLessEqual(len(record["evidence"]), 5)
        self.assertEqual(lines[0]["value"], 12500.0)
        self.assertEqual(lines[0]["unit"], "GBP")
        self.assertEqual(lines[0]["evidence"][0]["doc_id"], fixtures.MEMO)
        self.assertIn("Question: What reserve is held", answerer.prompts[0].text)

    def test_ask_twice_on_one_index(self):
        queries = self.write_jsonl(
            "batch.jsonl",
            [{"id": "q_a", "question": "Impeller unit price?", "answer_type": "money"}],
        )
        first = self.root / "first.jsonl"
        second = self.root / "second.jsonl"
        for out in (first, second):
            run_ask(
                self.cfg,
                self.index_dir,
                queries,
                out,
                embedder=HashEmbedder(),
                answerer=EchoAnswerer(),
            )
        self.assertEqual(first.read_text(), second.read_text())

    def test_table_command(self):
        requests = self.write_jsonl(
            "tables.jsonl",
            [
                {"id": "t_invoice", "doc_id": fixtures.INVOICE, "page": 1},
                {"id": "t_memo", "doc_id": fixtures.MEMO, "page": 1},
            ],
        )
        out = self.root / "tables"
        argv = [
            "--quiet",
            "table",
            "--index",
            str(self.index_dir),
            "--requests",
            str(requests),
            "--out",
            str(out),
        ]
        with self.assertLogs("claims_archive.tables.export", level="WARNING") as logged:
            status = cli.main(argv)
        self.assertEqual(status, 0)
        self.assertIn("no table found", logged.output[0])
        html = (out / "t_invoice.html").read_text()
        self.assertEqual(html.count("<table>"), 1)
        self.assertIn("<th>Unit price</th>", html)
        self.assertIn("<td>Impeller</td>", html)
        self.assertFalse((out / "t_memo.html").exists())

    def test_ingest_is_repeatable(self):
        again = self.root / "index-again"
        run_ingest(
            self.cfg, self.archive, again, embedder=HashEmbedder(), ocr_factory=OCR
        )
        for name in (
            "pages.jsonl",
            "passages.jsonl",
            "tables.jsonl",
            "dense.npy",
            "bm25_vocab.json",
        ):
            self.assertEqual(
                (again / name).read_bytes(), (self.index_dir / name).read_bytes(), name
            )


class OcrPoolTest(unittest.TestCase):
    def test_pool_matches_single_process(self):
        cfg = settings(workers=2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "form.pdf"
            fixtures.write_form_scan(path)
            jobs = [
                OcrJob(str(path), 0, 72),
                OcrJob(str(path), 0, 72),
                OcrJob(str(path), 5, 72),
            ]
            with self.assertLogs("claims_archive.ingest.ocr", level="WARNING"):
                pooled = run_ocr(jobs, OCR, cfg.ingest.ocr_workers)
                inline = run_ocr(jobs, OCR, 1)
        self.assertEqual(pooled, inline)
        self.assertEqual([w.text for w in pooled[0]][:2], ["Inspection", "form"])
        self.assertIsNone(pooled[2])


if __name__ == "__main__":
    unittest.main()
