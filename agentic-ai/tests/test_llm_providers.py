import os, sys, types, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
# Stand-ins: the real retry helper lives in triage.extraction; the real SDK is not needed here.
retry_mod = types.ModuleType("triage.extraction.llm_common")
retry_mod.with_retry = lambda fn, **_: fn()
sys.modules.setdefault("triage", types.ModuleType("triage"))
sys.modules.setdefault("triage.extraction", types.ModuleType("triage.extraction"))
sys.modules["triage.extraction.llm_common"] = retry_mod
openai_mod = types.ModuleType("openai")
openai_mod.OpenAI = lambda **kw: None
sys.modules.setdefault("openai", openai_mod)

from assistant import llm
from assistant.service import ChatReply


def _resp(content="", tool_calls=None):
    msg = types.SimpleNamespace(content=content, tool_calls=tool_calls)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


class FakeClient:
    def __init__(self, resp=None, error=None):
        self.resp, self.error = resp, error
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        if self.error:
            raise self.error
        return self.resp


class Named:
    def __init__(self, name, reply=None, error=None):
        self.name, self._reply, self._error = name, reply, error

    def complete(self, messages, tools):
        if self._error:
            raise self._error
        return self._reply


class ProviderTests(unittest.TestCase):
    def test_parses_tool_call(self):
        call = types.SimpleNamespace(id="t1", function=types.SimpleNamespace(name="list_needing_attention", arguments="{}"))
        chat = llm.ProviderChat("groq", client=FakeClient(_resp("", [call])), model="m")
        self.assertEqual(chat.complete([], []).tool_calls[0].name, "list_needing_attention")

    def test_plain_answer(self):
        chat = llm.ProviderChat("gemini", client=FakeClient(_resp("Two invoices.")), model="m")
        self.assertEqual(chat.complete([], []).content, "Two invoices.")

    def test_model_required_when_no_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                llm.ProviderChat("nvidia", client=FakeClient(_resp("x")))

    def test_groq_default_model(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(llm.ProviderChat("groq", client=FakeClient(_resp("x"))).model, "openai/gpt-oss-120b")


class FallbackTests(unittest.TestCase):
    def test_second_provider_answers_when_first_fails(self):
        chain = llm.FallbackChat([Named("groq", error=RuntimeError("429")), Named("gemini", reply=ChatReply("ok"))])
        self.assertEqual(chain.complete([], []).content, "ok")

    def test_all_failing_raises_last_error(self):
        chain = llm.FallbackChat([Named("groq", error=RuntimeError("a")), Named("gemini", error=RuntimeError("b"))])
        with self.assertRaises(RuntimeError) as ctx:
            chain.complete([], [])
        self.assertEqual(str(ctx.exception), "b")

    def test_empty_chain_is_rejected(self):
        with self.assertRaises(ValueError):
            llm.FallbackChat([])


class EnvTests(unittest.TestCase):
    def test_answering_chain_uses_order_and_skips_unconfigured(self):
        env = {"ASSISTANT_LLM_PROVIDERS": "nvidia,groq,gemini", "GROQ_API_KEY": "g", "GEMINI_API_KEY": "x",
               "GEMINI_MODEL": "gemini-flash", "NVIDIA_MODEL": "some-model"}
        with mock.patch.dict(os.environ, env, clear=True):
            chain = llm.chat_from_env()
        self.assertEqual([c.name for c in chain._chats], ["groq", "gemini"])  # nvidia has no key

    def test_compare_list_leaves_out_answering_providers(self):
        env = {"ASSISTANT_LLM_PROVIDERS": "groq", "ASSISTANT_COMPARE_PROVIDERS": "groq,gemini,nvidia",
               "GROQ_API_KEY": "g", "GEMINI_API_KEY": "x", "GEMINI_MODEL": "gemini-flash", "NVIDIA_API_KEY": "n"}
        with mock.patch.dict(os.environ, env, clear=True):
            names = [c.name for c in llm.compare_chats_from_env()]
        self.assertEqual(names, ["gemini"])  # groq answers users; nvidia has no model set, so skipped

    def test_unknown_provider_is_rejected(self):
        with mock.patch.dict(os.environ, {"ASSISTANT_LLM_PROVIDERS": "openai"}, clear=True):
            with self.assertRaises(ValueError):
                llm.chat_from_env()

if __name__ == "__main__":
    unittest.main()
