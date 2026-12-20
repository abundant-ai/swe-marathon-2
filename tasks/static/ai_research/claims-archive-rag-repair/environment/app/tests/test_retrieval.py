import tempfile
import unittest
from pathlib import Path

import numpy as np
from claims_archive.bm25 import Bm25Index, tokenize
from claims_archive.chunk import Passage, page_passages
from claims_archive.config import Retrieve, Visual
from claims_archive.index import Index, PageRecord, write_index
from claims_archive.retrieve import Retriever

from .stubs import HashEmbedder

TEXTS = {
    (
        "DOCAAAAAAA",
        1,
    ): "Invoice from Harlow Pumps Limited for the Leeds pump repair. Total 1,250.00",
    ("DOCAAAAAAA", 2): "Terms and conditions of supply. Payment within thirty days.",
    (
        "DOCBBBBBBB",
        1,
    ): "Inspection form for the boiler at the Wigan site. Pressure 8.4 bar.",
    (
        "DOCCCCCCCC",
        1,
    ): "Quarterly loss report. Fire losses in Scotland were low this quarter.",
}


class Bm25Test(unittest.TestCase):
    def test_tokenize_drops_stopwords(self):
        self.assertEqual(
            tokenize("What was the Total of INV-25-00412?"),
            ["total", "inv", "25", "00412"],
        )

    def test_ranking(self):
        texts = list(TEXTS.values())
        bm25 = Bm25Index.build(texts)
        scores = bm25.scores("boiler pressure Wigan")
        self.assertEqual(int(np.argmax(scores)), 2)
        self.assertTrue(np.all(bm25.scores("zebra") == 0))

    def test_save_and_load(self):
        bm25 = Bm25Index.build(list(TEXTS.values()))
        with tempfile.TemporaryDirectory() as tmp:
            bm25.save(Path(tmp))
            again = Bm25Index.load(Path(tmp))
        np.testing.assert_allclose(
            again.scores("pump repair"), bm25.scores("pump repair")
        )


class ChunkTest(unittest.TestCase):
    def test_one_passage_per_page(self):
        self.assertEqual(
            page_passages("D", 3, "line one\nline two", 8000),
            [Passage("D", 3, "line one\nline two")],
        )

    def test_long_page_splits_on_lines(self):
        text = "\n".join(f"line {i:03d}" for i in range(100))
        passages = page_passages("D", 1, text, 200)
        self.assertGreater(len(passages), 1)
        self.assertEqual("\n".join(p.text for p in passages), text)
        self.assertTrue(all(len(p.text) <= 200 for p in passages))

    def test_blank_page_has_no_passage(self):
        self.assertEqual(page_passages("D", 1, "  \n ", 8000), [])


class RetrieverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        passages = [Passage(doc, page, text) for (doc, page), text in TEXTS.items()]
        embedder = HashEmbedder()
        pages = [PageRecord(doc, page, 595.0, 842.0, "text") for doc, page in TEXTS]
        write_index(
            root,
            {"source": str(root), "documents": {}},
            pages,
            passages,
            embedder.encode_passages([p.text for p in passages]),
            Bm25Index.build([p.text for p in passages]),
        )
        self.retriever = Retriever(Index(root), embedder, Retrieve(), Visual())

    def tearDown(self):
        self.tmp.cleanup()

    def test_best_page_first(self):
        (hits,) = self.retriever.search(
            ["pressure reading on the Wigan boiler inspection"], 3
        )
        self.assertEqual((hits[0].doc_id, hits[0].page), ("DOCBBBBBBB", 1))
        self.assertEqual(len(hits), 3)

    def test_scores_descend_and_ties_are_ordered(self):
        (hits,) = self.retriever.search(["xylophone"], 4)
        keys = [(h.doc_id, h.page) for h in hits]
        self.assertEqual(keys, sorted(keys))
        (hits,) = self.retriever.search(["Harlow pump invoice total"], 4)
        scores = [h.score for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_repeatable(self):
        first = self.retriever.search(["fire losses Scotland", "payment terms"], 2)
        second = self.retriever.search(["fire losses Scotland", "payment terms"], 2)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
