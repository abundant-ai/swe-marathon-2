import unittest

from claims_archive.layout.lines import Char, Word, group_runs, words_from_chars
from claims_archive.layout.order import reading_order, rows_text


def chars(text, x, y, width=5.0, height=10.0):
    out = []
    for i, ch in enumerate(text):
        if ch == " ":
            out.append(Char(" ", 0, 0, 0, 0))
        else:
            out.append(Char(ch, x + i * width, y, x + (i + 1) * width, y + height))
    return out


def word(text, x0, y0, width=None, height=10.0):
    width = width if width is not None else 5.0 * len(text)
    return Word(text, x0, y0, x0 + width, y0 + height)


class WordsFromCharsTest(unittest.TestCase):
    def test_spaces_split_words(self):
        words = words_from_chars(chars("Seal kit", 10, 100))
        self.assertEqual([w.text for w in words], ["Seal", "kit"])
        self.assertAlmostEqual(words[0].x0, 10)
        self.assertAlmostEqual(words[1].x0, 35)

    def test_gap_without_space_splits(self):
        stream = chars("Qty", 10, 100) + chars("2", 60, 100)
        self.assertEqual([w.text for w in words_from_chars(stream)], ["Qty", "2"])

    def test_new_line_splits(self):
        stream = chars("Total", 10, 100) + chars("VAT", 40, 120)
        self.assertEqual([w.text for w in words_from_chars(stream)], ["Total", "VAT"])


class RunsTest(unittest.TestCase):
    def test_close_words_form_one_run(self):
        runs = group_runs(
            [word("Harlow", 10, 50), word("Pumps", 45, 50), word("Limited", 75, 50)]
        )
        self.assertEqual([r.text for r in runs], ["Harlow Pumps Limited"])

    def test_wide_gap_starts_new_run(self):
        runs = group_runs([word("Subtotal", 10, 50), word("1,250.00", 200, 50)])
        self.assertEqual(sorted(r.text for r in runs), ["1,250.00", "Subtotal"])

    def test_run_box(self):
        (run,) = group_runs([word("Invoice", 10, 50), word("total", 50, 51)])
        self.assertEqual(run.bbox, (10, 50, 75, 61))


class ReadingOrderTest(unittest.TestCase):
    def test_rows_top_to_bottom_left_to_right(self):
        runs = group_runs(
            [
                word("Second", 10, 80),
                word("line", 45, 80),
                word("Date:", 300, 40),
                word("First", 10, 40),
                word("Third", 10, 120),
            ]
        )
        rows = reading_order(runs)
        self.assertEqual(
            [[r.text for r in row] for row in rows],
            [["First", "Date:"], ["Second line"], ["Third"]],
        )

    def test_rows_text(self):
        runs = group_runs(
            [word("Qty", 10, 40), word("2", 100, 40), word("Seal", 10, 60)]
        )
        self.assertEqual(rows_text(reading_order(runs)), "Qty  2\nSeal")

    def test_slightly_uneven_baselines_share_a_row(self):
        runs = group_runs([word("Total", 10, 40), word("565.00", 200, 42)])
        self.assertEqual(len(reading_order(runs)), 1)


if __name__ == "__main__":
    unittest.main()
