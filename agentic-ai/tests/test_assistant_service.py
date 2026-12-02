import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from assistant.service import AssistantUser, ChatReply, ToolCall, ask, REFUSAL

USER = AssistantUser(user_id="u1", role="AP_PROCESSOR")
CATALOG = [{"name": "list_needing_attention", "description": "Blocked invoices", "params": {}},
           {"name": "get_invoice_status", "description": "Why blocked", "params": {"invoice_id": "The invoice ID"}}]


class FakeApCore:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def catalog(self, user):
        return CATALOG

    def run(self, user, name, args):
        self.calls.append((name, args))
        return self.results.get(name, {"status": "OK"})


class ScriptedChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.tools_seen = []

    def complete(self, messages, tools):
        self.tools_seen.append([t["function"]["name"] for t in tools])
        return self.replies.pop(0)


def call(name, args="{}", cid="t1"):
    return ToolCall(id=cid, name=name, arguments=args)


class AssistantServiceTests(unittest.TestCase):
    def test_answer_from_tool_result_cites_its_invoice(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": ["IHYDCN260825002"]}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]),
                             ChatReply("Invoice IHYDCN260825002 needs review.")])
        out = ask("Which invoices need attention?", USER, ap, chat)
        self.assertEqual(out["cites"], ["IHYDCN260825002"])
        self.assertIn("IHYDCN260825002", out["answer"])
        self.assertEqual(ap.calls, [("list_needing_attention", {})])

    def test_invoice_not_from_any_tool_result_is_refused(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": []}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]),
                             ChatReply("Invoice INV99999999 is blocked.")])
        self.assertEqual(ask("Which are blocked?", USER, ap, chat)["answer"], REFUSAL)

    def test_tool_outside_catalog_is_denied_and_not_run(self):
        ap = FakeApCore({})
        chat = ScriptedChat([ChatReply("", [call("delete_everything")]), ChatReply("I cannot do that.")])
        ask("Delete all", USER, ap, chat)
        self.assertEqual(ap.calls, [])

    def test_bad_json_arguments_are_not_run(self):
        ap = FakeApCore({})
        chat = ScriptedChat([ChatReply("", [call("get_invoice_status", "not json")]), ChatReply("Could not check.")])
        out = ask("Why is it blocked?", USER, ap, chat)
        self.assertEqual(ap.calls, [])
        self.assertEqual(out["answer"], "Could not check.")

    def test_not_available_reason_is_returned_verbatim(self):
        ap = FakeApCore({"list_needing_attention": {"status": "NOT_AVAILABLE", "reason": "Needs SAP data."}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")])])
        out = ask("Overdue?", USER, ap, chat)
        self.assertEqual((out["answer"], out["cites"]), ("Needs SAP data.", []))

    def test_trace_lists_tools_called(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": []}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]), ChatReply("None are blocked.")])
        out = ask("Which?", USER, ap, chat)
        self.assertEqual([t["tool"] for t in out["trace"]], ["list_needing_attention"])

    def test_only_catalog_tools_are_offered_to_the_model(self):
        chat = ScriptedChat([ChatReply("Hello.")])
        ask("hi", USER, FakeApCore({}), chat)
        self.assertEqual(chat.tools_seen[0], ["list_needing_attention", "get_invoice_status"])

    def test_slash_style_invoice_from_tool_is_allowed(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": ["15/002344/16/2606/01"]}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]),
                             ChatReply("Invoice 15/002344/16/2606/01 is blocked.")])
        out = ask("Which?", USER, ap, chat)
        self.assertEqual(out["cites"], ["15/002344/16/2606/01"])

    def test_invented_slash_style_invoice_is_refused(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": ["FE/1153/2026"]}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]),
                             ChatReply("Invoice FE/9999/2026 is blocked.")])
        self.assertEqual(ask("Which?", USER, ap, chat)["answer"], REFUSAL)

    def test_dates_and_amounts_are_not_refused(self):
        ap = FakeApCore({"get_ap_liability": {"status": "OK", "invoice_ids": []}})
        chat = ScriptedChat([ChatReply("", [call("get_ap_liability", '{"period": "2026-11"}')]),
                             ChatReply("Liability for 2026-11 is 150000 SAR, updated 01/12/2026.")])
        self.assertEqual(ask("Liability?", USER, ap, chat)["answer"],
                         "Liability for 2026-11 is 150000 SAR, updated 01/12/2026.")

    def test_unnumbered_case_label_is_allowed(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK",
                         "invoice_ids": ["unnumbered case 12f63af1"]}})
        chat = ScriptedChat([ChatReply("", [call("list_needing_attention")]),
                             ChatReply("unnumbered case 12f63af1 needs an invoice number.")])
        out = ask("Which?", USER, ap, chat)
        self.assertIn("unnumbered case 12f63af1", out["cites"])

    def test_step_limit_gives_refusal(self):
        ap = FakeApCore({"list_needing_attention": {"status": "OK", "invoice_ids": []}})
        replies = [ChatReply("", [call("list_needing_attention", cid=str(i))]) for i in range(4)]
        self.assertEqual(ask("loop", USER, ap, ScriptedChat(replies), max_steps=4)["answer"], REFUSAL)

if __name__ == "__main__":
    unittest.main()
