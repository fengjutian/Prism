import io
import json
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from prism_tools import ToolRegistry
from prism_tools.business_catalog import TOOLS
from prism_tools.engines import business
from prism_tools.transport import encode

try:
    import pymupdf
    from docx import Document
    from openpyxl import Workbook, load_workbook
except ImportError:
    Workbook = None
try:
    import pyarrow
except ImportError:
    pyarrow = None


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.r = ToolRegistry()
        self.files = {
            "a": b"id,n,x\nA,1,2\nB,2,4\nC,3,6\nD,4,8\nE,100,200",
            "b": b"id,n,x\nA,1.01,2\nB,5,4\nF,6,12",
            "t": "Prism Test\n发票号码：001\n金额：￥1,234.56\n到期日：2025-01-01\n13812345678".encode(),
            "v": "Prism Test\n金额：10".encode(),
            "f": b"id,date,credit,debit,invoice_number,category,due_date,amount,budget,actual\n"
            b"1,2025-01-01,5,,001,A,2025-01-01,5,4,5\n2,2025-01-02,,2,001,B,2025-01-03,2,3,2",
        }

    def call(self, name, **a):
        result = self.r.execute(name, a, read_bytes=self.files.__getitem__)
        json.dumps(encode(result), allow_nan=False)
        return result

    def test_catalog(self):
        self.assertEqual(len(TOOLS), 53)
        for name, (_, keys, read) in TOOLS.items():
            d = self.r.describe(name)
            self.assertTrue(d.portable)
            self.assertEqual(d.read_only, read)
            self.assertEqual(d.arguments, tuple(keys.split()))
            with self.assertRaises(ValueError):
                self.call(name, unexpected=True)

    def test_data(self):
        args = {"paths": ["a", "b"], "key": "id"}
        self.assertEqual(self.call("data.diff", **args)["added"], ["F"])
        for name in ("data.reconcile", "finance.reconcile"):
            report = self.call(name, **args, amount="n", tolerance="0.01")
            self.assertEqual(report["matched"], ["A"])
            self.assertEqual(report["changed"], [{"key": "B", "delta": "3.00"}])
        self.assertEqual(len(self.call("data.fuzzy_join", **args, threshold=1)), 2)
        self.assertEqual(self.call("data.profile", path="a")["rows"], 5)
        self.assertEqual(
            self.call("data.validate", path="a", rules={"n": {"max": 10}}), [{"row": 5, "column": "n"}]
        )
        self.assertEqual(self.call("data.mask", path="a", columns=["id"])[0]["id"], "***")
        self.assertEqual(self.call("data.anomaly", path="a", column="n")[0]["row"], 5)
        self.assertAlmostEqual(self.call("data.correlation", path="a", x="n", y="x")["correlation"], 1)
        self.assertEqual(len(self.call("data.forecast", path="a", column="x", steps=2)), 2)
        self.files["a"] = b"id,n\nA,1\nA,2"
        with self.assertRaises(ValueError):
            self.call("data.diff", **args)

    def test_optional(self):
        for extra, name in (("parquet", "data.parquet"), ("office", "excel.quality_check")):
            with patch.dict(business._LOADERS, {extra: unavailable}), self.assertRaisesRegex(ImportError, extra):
                self.call(name, path="a")

    @unittest.skipUnless(pyarrow, "parquet extra")
    def test_parquet(self):
        _, self.files["p"] = self.call("data.parquet", path="a")
        self.assertEqual(json.loads(self.call("data.parquet", path="p")[1])[0]["id"], "A")

    def test_finance(self):
        self.assertEqual(self.call("finance.invoice_parse", path="t")["amount"], "1234.56")
        self.assertEqual(self.call("finance.invoice_duplicate", path="f"), {"001": 2})
        self.assertEqual(self.call("finance.bank_statement", path="f")[1]["amount"], "2.00")
        self.assertEqual(len(self.call("finance.expense_check", path="f", limits={"A": 4, "B": 2})), 1)
        self.assertEqual(self.call("finance.aging_analysis", path="f", as_of="2025-01-03")["current"], "2.00")
        self.assertEqual(self.call("finance.budget_variance", path="f")[0]["variance"], "1.00")
        for n, expected in (
            ("100010001.05", "壹亿零壹万零壹元零伍分"),
            (0, "零元整"),
            ("-10.51", "负壹拾元伍角壹分"),
        ):
            self.assertEqual(self.call("finance.amount_uppercase", amount=n)["uppercase"], expected)

    def test_documents(self):
        paths = ["t", "v"]
        for name in ("document.compare", "knowledge.version_diff"):
            self.assertIn("+金额：10", self.call(name, paths=paths)["diff"])
        for name in ("document.check_consistency", "knowledge.conflict"):
            self.assertIn("金额", self.call(name, paths=paths))
        self.assertEqual(self.call("document.classify", path="t", labels={"bill": ["金额"]})["label"], "bill")
        schema = {"properties": {"发票号码": {"type": "string"}}, "required": ["日期"]}
        extracted = self.call("document.extract_fields", path="t", schema=schema)
        self.assertEqual(extracted, {"fields": {"发票号码": "001"}, "missing": ["日期"]})
        self.assertEqual(self.call("document.detect_pii", path="t")[0]["type"], "phone")
        self.assertNotIn(b"13812345678", self.call("document.redact", path="t")[1])
        self.assertEqual(self.call("document.timeline", path="t")[0]["date"], "2025-01-01")
        self.assertEqual(len(set(self.call("document.batch_rename", paths=paths).values())), 2)
        self.assertFalse(self.call("document.verify_citations", paths=paths, quotes=["missing"])["missing"])

    def test_knowledge(self):
        paths = ["t", "v"]
        args = {"paths": paths, "query": "Prism"}
        self.assertEqual(self.call("knowledge.hybrid_search", **args)["mode"], "bm25")
        self.r = ToolRegistry(embed=lambda texts: [[1.0, 0.0] for _ in texts])
        hybrid = self.call("knowledge.hybrid_search", **args)
        self.assertEqual(hybrid["mode"], "hybrid")
        self.assertEqual(hybrid["hits"][0]["vector"], 1)
        self.assertTrue(self.call("knowledge.rerank", **args))
        self.assertEqual(self.call("knowledge.citation", **args)["Prism"][0]["line"], 1)
        self.assertEqual(self.call("knowledge.coverage", paths=paths, topics=["Prism", "X"])["missing"], ["X"])
        self.assertEqual(
            self.call("knowledge.stale_check", paths=paths, as_of="2026-01-01"), {"t": "expired", "v": "unknown"}
        )
        self.assertIn("Prism", self.call("knowledge.entity_extract", path="t"))
        self.assertEqual(self.call("knowledge.graph", paths=paths)["edges"][0]["count"], 2)
        self.files["copy"] = self.files["v"]
        self.assertEqual(self.call("knowledge.deduplicate", paths=["v", "copy"], threshold=1)[0]["score"], 1)

    @unittest.skipUnless(Workbook, "office extra")
    def test_office(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["id", "amount", "other"])
        sheet.append(["A", 10, "=B2+1"])
        sheet.append(["B", 20, "{{name}}"])
        book.copy_worksheet(sheet).title = "second"
        book["second"]["B2"] = 12
        self.files["one"] = saved(book)
        sheet["B2"] = 15
        self.files["two"] = saved(book)
        paths = ["one", "two"]
        self.assertEqual(len(self.call("excel.compare_workbooks", paths=paths)["changes"]), 1)
        self.assertEqual(self.call("excel.formula_trace", path="one")[0]["references"], ["B2"])
        self.assertTrue(self.call("excel.formula_explain", path="one")[0]["tokens"])
        self.assertEqual(self.call("excel.quality_check", path="one"), [])
        out = self.call(
            "excel.reconcile", path="one", sheets=["Sheet", "second"], key="id", amount="amount", tolerance=0
        )
        self.assertEqual(reopen(out).active["D2"].value, "changed")
        self.assertEqual(reopen(self.call("excel.consolidate", paths=paths)).active.max_row, 5)
        updated = self.call("excel.batch_update", path="one", key="id", records=[{"id": "A", "other": "=1"}])
        self.assertEqual(reopen(updated).active["C2"].data_type, "s")
        dashboard = self.call("excel.group_dashboard", path="one", column="id", amount="amount")
        self.assertTrue(reopen(dashboard)["Dashboard"]._charts)
        with ZipFile(io.BytesIO(self.call("excel.split_by_column", path="one", column="id")[1])) as z:
            self.assertEqual(len(z.namelist()), 2)
        with ZipFile(io.BytesIO(self.call("excel.template_fill", path="one", records=[{"name": "OK"}])[1])) as z:
            self.assertEqual(load_workbook(io.BytesIO(z.read("report-1.xlsx"))).active["C3"].value, "OK")
        doc = Document()
        doc.add_paragraph("Test")
        for i in range(2):
            table = doc.add_table(rows=2, cols=1)
            table.cell(0, 0).text = "Header"
            table.cell(1, 0).text = str(i)
        self.files["doc"] = saved(doc)
        self.assertEqual(len(self.call("document.extract_tables", path="doc")[0]["rows"]), 2)
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((50, 50), "Test")
            self.files["pdf"] = pdf.tobytes()
        self.assertEqual(len(self.call("knowledge.citation", paths=["doc", "pdf"], query="Test")["Test"]), 2)


def unavailable():
    raise ImportError


def saved(book):
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def reopen(result):
    return load_workbook(io.BytesIO(result[1]))
