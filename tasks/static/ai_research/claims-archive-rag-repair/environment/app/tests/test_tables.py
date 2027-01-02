import tempfile
import unittest
from pathlib import Path

from claims_archive.config import Tables
from claims_archive.ingest.pdf import Rule, open_document, page_rules
from claims_archive.layout.lines import Word, group_runs
from claims_archive.tables.detect import (
    cluster_positions,
    merge_collinear,
    ruled_regions,
)
from claims_archive.tables.extract import Table, find_tables
from claims_archive.tables.html import table_html

from . import fixtures


def w(text, x0, y0, height=10.0):
    return Word(text, x0, y0, x0 + 5.0 * len(text), y0 + height)


def grid_rules(xs, ys):
    rules = [Rule(xs[0], y, xs[-1], y) for y in ys]
    rules += [Rule(x, ys[0], x, ys[-1]) for x in xs]
    return rules


def texts(table):
    return [[c.text for c in row] for row in table.rows]


class DetectTest(unittest.TestCase):
    def test_cluster_positions(self):
        self.assertEqual(cluster_positions([10.0, 10.5, 30.0, 11.0]), [10.5, 30.0])

    def test_cell_borders_merge_into_one_rule(self):
        merged = merge_collinear(
            [Rule(0, 50, 100, 50), Rule(100, 50, 200, 50), Rule(0, 80, 50, 80)]
        )
        self.assertIn(Rule(0, 50, 200, 50), merged)
        self.assertEqual(len(merged), 2)

    def test_lone_rule_is_not_a_region(self):
        self.assertEqual(ruled_regions([Rule(10, 40, 300, 40)]), [])

    def test_field_box_is_not_a_table(self):
        runs = group_runs([w("Inspector:", 14, 15), w("Okafor", 80, 15)])
        self.assertEqual(
            find_tables(runs, grid_rules([10, 200], [10, 40]), Tables()), []
        )

    def test_grid_is_a_region(self):
        (region,) = ruled_regions(grid_rules([10, 100, 200], [10, 30, 50, 70]))
        self.assertTrue(region.ruled)
        self.assertEqual(region.bbox, (10, 10, 200, 70))


class ExtractTest(unittest.TestCase):
    settings = Tables()

    def test_ruled_grid(self):
        rules = grid_rules([10, 100, 160, 240], [10, 30, 50, 70])
        words = [
            w("Item", 14, 15),
            w("Qty", 104, 15),
            w("Amount", 164, 15),
            w("Seal", 14, 35),
            w("2", 104, 35),
            w("90.00", 164, 35),
            w("Labour", 14, 55),
            w("3", 104, 55),
            w("165.00", 164, 55),
        ]
        (table,) = find_tables(group_runs(words), rules, self.settings)
        self.assertEqual(
            texts(table),
            [
                ["Item", "Qty", "Amount"],
                ["Seal", "2", "90.00"],
                ["Labour", "3", "165.00"],
            ],
        )
        self.assertTrue(table.ruled)

    def test_unruled_table_from_alignment(self):
        words = []
        rows = [
            ("Region", "Paid", "Count"),
            ("North", "412.00", "14"),
            ("South", "88.00", "4"),
            ("East", "45.10", "3"),
        ]
        for i, row in enumerate(rows):
            for x, text in zip((20, 160, 300), row):
                words.append(w(text, x, 100 + i * 14))
        (table,) = find_tables(group_runs(words), [], self.settings)
        self.assertEqual(texts(table), [list(r) for r in rows])
        self.assertFalse(table.ruled)

    def test_prose_is_not_a_table(self):
        words = [
            w("Claims", 20, 100),
            w("rose", 60, 100),
            w("sharply", 90, 100),
            w("in", 20, 114),
            w("May", 35, 114),
        ]
        self.assertEqual(find_tables(group_runs(words), [], self.settings), [])

    def test_json_round_trip(self):
        rules = grid_rules([10, 100, 160, 240], [10, 30, 50])
        words = [
            w("Item", 14, 15),
            w("Qty", 104, 15),
            w("Net", 164, 15),
            w("Pump", 14, 35),
            w("1", 104, 35),
            w("9", 164, 35),
        ]
        (table,) = find_tables(group_runs(words), rules, self.settings)
        again = Table.from_json(table.to_json())
        self.assertEqual(texts(again), texts(table))
        self.assertEqual(again.header_rows, 1)


class HtmlTest(unittest.TestCase):
    def test_header_and_body(self):
        table = Table.from_json(
            {
                "bbox": [0, 0, 10, 10],
                "ruled": True,
                "rows": [
                    [["Item", None], ["Amount", None]],
                    [["Nuts & bolts", None], ["<5", None]],
                ],
            }
        )
        html = table_html(table)
        self.assertIn("<thead>\n<tr><th>Item</th><th>Amount</th></tr>\n</thead>", html)
        self.assertIn("<td>Nuts &amp; bolts</td><td>&lt;5</td>", html)
        self.assertEqual(html.count("<table>"), 1)


class PdfTablesTest(unittest.TestCase):
    def test_rulings_and_table_from_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "invoice.pdf"
            fixtures.write_invoice(path)
            pdf = open_document(path)
            try:
                rules = page_rules(pdf[0], 2.0, 8.0)
            finally:
                pdf.close()
        horizontal = [r for r in rules if r.horizontal]
        vertical = [r for r in rules if not r.horizontal]
        self.assertEqual(len(horizontal), len(fixtures.INVOICE_LINES) + 2)
        self.assertEqual(len(vertical), 5)
        top = min(r.y0 for r in horizontal)
        self.assertAlmostEqual(top, 140.0, places=1)


if __name__ == "__main__":
    unittest.main()
