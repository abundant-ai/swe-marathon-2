import contextlib
import io
import unittest

from claims_archive import config
from claims_archive.cli import build_parser


class ConfigTest(unittest.TestCase):
    def test_bundled_file_loads(self):
        cfg = config.load(config.DEFAULT_PATH)
        self.assertEqual(cfg.ingest.ocr_workers, 14)
        self.assertEqual(cfg.answer.max_citations, 5)
        self.assertTrue(cfg.models.answerer.startswith("/models/"))

    def test_defaults_fill_missing_keys(self):
        cfg = config.from_dict({"answer": {"batch_size": 8}})
        self.assertEqual(cfg.answer.batch_size, 8)
        self.assertEqual(cfg.answer.context_pages, config.Answer().context_pages)

    def test_ints_accepted_for_floats(self):
        self.assertEqual(
            config.from_dict({"retrieve": {"dense_weight": 1}}).retrieve.dense_weight,
            1.0,
        )

    def test_unknown_keys_are_ignored(self):
        with self.assertLogs("claims_archive.config", level="WARNING"):
            cfg = config.from_dict({"answer": {"temperature": 0.2}, "extras": {}})
        self.assertEqual(cfg.answer, config.Answer())

    def test_wrong_type_is_an_error(self):
        with self.assertRaises(ValueError):
            config.from_dict({"visual": {"enabled": "yes"}})


class ParserTest(unittest.TestCase):
    def test_commands(self):
        parser = build_parser()
        args = parser.parse_args(
            ["ingest", "/data/archive", "--index", "/srv/archive-index"]
        )
        self.assertEqual(
            (args.command, str(args.source), str(args.index)),
            ("ingest", "/data/archive", "/srv/archive-index"),
        )
        args = parser.parse_args(
            ["ask", "--index", "i", "--queries", "q.jsonl", "--out", "a.jsonl"]
        )
        self.assertEqual(args.command, "ask")
        args = parser.parse_args(
            ["table", "--index", "i", "--requests", "t.jsonl", "--out", "html"]
        )
        self.assertEqual(args.command, "table")

    def test_missing_option_exits(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(["ask", "--index", "i"])


if __name__ == "__main__":
    unittest.main()
