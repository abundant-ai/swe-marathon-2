import unittest

from claims_archive.answer.normalize import clean, match_choice, normalize, parse_date
from claims_archive.answer.prompt import Query


def q(kind, **extra):
    return Query(id="q_test", question="?", answer_type=kind, **extra)


class MoneyTest(unittest.TestCase):
    def test_pounds(self):
        self.assertEqual(normalize("£1,250.00", q("money")), (1250.0, "GBP"))

    def test_dollars_and_euros(self):
        self.assertEqual(normalize("$3,400.10", q("money")), (3400.1, "USD"))
        self.assertEqual(normalize("€980.50", q("money")), (980.5, "EUR"))

    def test_sentence_reply(self):
        self.assertEqual(
            normalize("The total is £57,748.08.", q("money")), (57748.08, "GBP")
        )

    def test_unreadable_reply_is_kept_as_text(self):
        value, _ = normalize("see attached", q("money"))
        self.assertEqual(value, "see attached")


class OtherTypesTest(unittest.TestCase):
    def test_quantity_carries_requested_unit(self):
        self.assertEqual(normalize("8.4", q("quantity", unit="bar")), (8.4, "bar"))

    def test_count(self):
        self.assertEqual(normalize("14 claims", q("count")), (14, None))

    def test_percent(self):
        self.assertEqual(normalize("38.2%", q("percent")), (38.2, None))

    def test_dates(self):
        self.assertEqual(parse_date("14/03/2025"), "2025-03-14")
        self.assertEqual(parse_date("14 March 2025"), "2025-03-14")
        self.assertEqual(parse_date("2025-03-14"), "2025-03-14")
        self.assertEqual(parse_date("on 2025-03-14 at noon"), "2025-03-14")

    def test_enum(self):
        choices = ("fire", "flood", "breakdown")
        self.assertEqual(match_choice("Flood.", choices), "flood")
        self.assertEqual(match_choice("It was a breakdown", choices), "breakdown")
        self.assertEqual(normalize("FIRE", q("enum", choices=choices)), ("fire", None))

    def test_boolean(self):
        self.assertEqual(normalize("Yes.", q("boolean")), (True, None))
        self.assertEqual(normalize("no, it was not", q("boolean")), (False, None))

    def test_identifier(self):
        self.assertEqual(normalize("CL-25-04417.", q("id")), ("CL-25-04417", None))

    def test_clean_prefix_and_quotes(self):
        self.assertEqual(clean('Answer: "PX-55120"\nbecause...'), "PX-55120")


if __name__ == "__main__":
    unittest.main()
