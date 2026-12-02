import json, sqlite3, sys, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Stand-in for AP Core's db helper; the real one has the same loads(value, default) signature.
fake_db = types.ModuleType("ap_core.db")
fake_db.loads = lambda raw, default: json.loads(raw) if raw else default
sys.modules.setdefault("ap_core", types.ModuleType("ap_core")).__path__ = [str(ROOT / "ap_core")]
sys.modules["ap_core.db"] = fake_db

from ap_core.assistant.reader import DbCaseSource
from ap_core.assistant.tools import User
from ap_core.assistant.assistant import run_assistant
from ap_core.assistant.rule_model import rule_model

BLOCKED = {"summary": {"blocked": True}, "stages": {"approve": {"outcome": "NOT_RUN"}}}
USER = User(username="u1", roles=frozenset({"AP_PROCESSOR"}), supplier_ids=None)

def make_db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE cases (id TEXT, invoice_number TEXT, supplier_id TEXT, supplier_name TEXT, "
              "currency TEXT, total_amount TEXT, status TEXT, review_reason TEXT, validation_json TEXT, created_at TEXT)")
    rows = [
        ("c1", "IHYDCN260825002", "SUP-1", "Acme", "SAR", "100", "NEEDS_REVIEW", "Missing PO",
         json.dumps({"blocking": ["REQUIRED_FIELDS_MISSING"], "stage_status": BLOCKED}), "2026-12-01T10:00"),
        ("12f63af1-d8a0-43a0-a676-db9fa321be66", "", "SUP-2", "Beta", "", "", "NEEDS_REVIEW", "",
         json.dumps({"blocking": ["REQUIRED_FIELDS_MISSING"], "stage_status": BLOCKED}), "2026-12-01T09:00"),
        ("c3", "INV-3", "SUP-3", "Gamma", "SAR", "50", "APPROVED", "", "{}", "2026-12-01T08:00"),
    ]
    c.executemany("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    return c

class DbReaderTests(unittest.TestCase):
    def test_get_case_by_invoice_number_is_case_insensitive(self):
        case = DbCaseSource(make_db()).get_case("  ihydcn260825002 ")
        self.assertEqual(case["case_id"], "c1")
        self.assertIn("REQUIRED_FIELDS_MISSING", case["blockers"])

    def test_unnumbered_case_is_labelled_not_a_uuid(self):
        result = run_assistant("Which invoices need attention?", USER, DbCaseSource(make_db()), rule_model)
        self.assertIn("unnumbered case 12f63af1", result["answer"])
        self.assertNotIn("12f63af1-d8a0", result["answer"])

    def test_unnumbered_case_can_be_looked_up_by_its_label(self):
        case = DbCaseSource(make_db()).get_case("unnumbered case 12f63af1")
        self.assertEqual(case["case_id"], "12f63af1-d8a0-43a0-a676-db9fa321be66")

    def test_numbered_invoice_is_not_matched_by_label_lookup(self):
        self.assertIsNone(DbCaseSource(make_db()).get_case("unnumbered case IHYDCN"))

    def test_approved_case_is_not_flagged(self):
        result = run_assistant("Which invoices need attention?", USER, DbCaseSource(make_db()), rule_model)
        self.assertNotIn("INV-3", result["answer"])

    def test_unknown_invoice_returns_none(self):
        self.assertIsNone(DbCaseSource(make_db()).get_case("NOPE"))

if __name__ == "__main__":
    unittest.main()
