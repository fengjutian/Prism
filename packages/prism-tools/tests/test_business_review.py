import io
import unittest

from prism_tools import ToolRegistry

try:
    from openpyxl import Workbook, load_workbook
except ImportError:
    Workbook = None


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.files = {"a": b"id,dept,n\n1,A,10\n1,B,0\n", "b": b"id,dept,n\n1,A,11\n2,A,0\n"}
        self.args = {"paths": ["a", "b"], "keys": ["id", "dept"]}

    def call(self, name, **args):
        return ToolRegistry().execute(name, args, read_bytes=self.files.__getitem__)

    def test_diff(self):
        result = self.call("data.composite_diff", **self.args)
        self.assertEqual([x["status"] for x in result["details"]], ["changed", "removed", "added"])
        self.assertEqual(result["details"][0]["fields"], {"n": {"before": "10", "after": "11"}})
        self.files["a"] += b"1,A,1\n"
        with self.assertRaises(ValueError):
            self.call("data.composite_diff", **self.args)

    def test_reconcile(self):
        self.files["a"] += b"1,A,0.99\n"
        result = self.call("finance.group_reconcile", **self.args, amount="n", tolerance="0.01")
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["details"][0]["delta"], "0.01")
        self.assertEqual(result["details"][0]["left_count"], 2)
        self.assertEqual(result["details"][1]["status"], "removed")

    def test_validation(self):
        self.files["doc"] = b"n: 12\nn: bad\ndate: 2025-02-29"
        schema = {
            "required": ["id"],
            "properties": {"n": {"type": "integer", "maximum": 10}, "date": {"type": "date"}},
        }
        result = self.call("document.validate_fields", path="doc", schema=schema)
        self.assertFalse(result["valid"])
        self.assertEqual([x["issue"] for x in result["issues"]], ["missing", "duplicate", "range", "type", "type"])
        self.files["doc"] = b"id: x\nn: 10\ndate: 2024-02-29"
        self.assertTrue(self.call("document.validate_fields", path="doc", schema=schema)["valid"])

    def test_context(self):
        self.files["doc"] = b"first\r\nabc\r\ndef\r\nlast"
        result = self.call("knowledge.quote_context", paths=["doc"], query="bc\nde", radius=1)
        hit = result["hits"][0]
        self.assertEqual((hit["line"], hit["column"], hit["end_line"]), (2, 2, 3))
        self.assertEqual(hit["context"], "first\nabc\ndef\nlast")
        self.files["doc"] = b"x\n" * 101
        self.assertTrue(self.call("knowledge.quote_context", paths=["doc"], query="x", radius=0)["truncated"])

    @unittest.skipUnless(Workbook, "office extra")
    def test_report(self):
        for path, value in (("a", "=1+1"), ("b", "=2+2")):
            book = Workbook()
            book.active["A1"] = value
            stream = io.BytesIO()
            book.save(stream)
            self.files[path] = stream.getvalue()
        ext, body = self.call("excel.diff_report", paths=["a", "b"])
        self.assertEqual(ext, "xlsx")
        sheet = load_workbook(io.BytesIO(body)).active
        self.assertEqual(sheet["D2"].value, "=1+1")
        self.assertEqual(sheet["E2"].data_type, "s")
        self.assertEqual(sheet.auto_filter.ref, "A1:E2")
