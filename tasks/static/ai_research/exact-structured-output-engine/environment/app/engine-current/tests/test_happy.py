import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ssmcur.acceptor import Acceptor
from ssmcur.shapes import Compiled

ORDER = (
    '{"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},'
    ' "required": ["id"], "additionalProperties": false}'
)


def feed(schema, text, mode="compact"):
    acc = Acceptor(Compiled(schema), mode)
    st = acc.start()
    for ch in text:
        if not acc.step(st, ch):
            return None
    return acc, st


class HappyPath(unittest.TestCase):
    def test_order(self):
        acc, st = feed(ORDER, '{"id":12,"name":"pen"}')
        self.assertTrue(acc.accepting(st))

    def test_required(self):
        self.assertIsNone(feed(ORDER, '{"name":"pen"}'))

    def test_closed(self):
        self.assertIsNone(feed(ORDER, '{"id":1,"other":2}'))

    def test_spaces(self):
        acc, st = feed(ORDER, '{"id": 3, "name": "a"}', "ws:1")
        self.assertTrue(acc.accepting(st))

    def test_enum(self):
        s = '{"enum": ["red", "green"]}'
        self.assertIsNotNone(feed(s, '"gre'))
        self.assertIsNone(feed(s, '"blu'))


if __name__ == "__main__":
    unittest.main()
