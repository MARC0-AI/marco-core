"""Run with: python3 -m unittest discover tests"""

import os
import tempfile
import unittest
from pathlib import Path

from marco.audit import AuditLog
from marco.config import load_settings
from marco.executor import Executor
from marco.llm import parse_json_reply
from marco.planner import _validate, plan_with_llm, plan_with_rules
from marco.tools import TOOLS, Context, ToolError, _path


def make_settings(tmp):
    os.environ["MARCO_HOME"] = str(Path(tmp) / ".marco-home")
    os.environ["MARCO_WORKSPACE"] = str(Path(tmp) / "MARCO")
    os.environ["MARCO_ALLOWED_ROOT"] = tmp
    s = load_settings()
    s.home.mkdir(parents=True, exist_ok=True)
    s.workspace.mkdir(parents=True, exist_ok=True)
    return s


class FakeLLM:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply

    def complete_json(self, system, user):
        return self.reply

    def complete_text(self, system, user):
        return "```python\nprint('hi')\n```"


class RulesTest(unittest.TestCase):
    def tools_of(self, request):
        return [s.tool for s in plan_with_rules(request).steps]

    def test_email_draft_vs_send(self):
        self.assertEqual(self.tools_of("email sam@example.com about the meeting"), ["gmail.draft"])
        self.assertEqual(self.tools_of("send an email to sam@example.com about lunch"), ["gmail.send"])

    def test_code_request(self):
        self.assertEqual(self.tools_of("write a python script that renames screenshots"),
                         ["code.generate", "files.write", "code.open_in_vscode"])

    def test_chained(self):
        self.assertEqual(self.tools_of("open Spotify, then quit Safari"), ["apps.open", "apps.quit"])

    def test_files(self):
        self.assertEqual(self.tools_of("list files in ~/Downloads"), ["files.list"])
        self.assertEqual(self.tools_of("delete ~/Desktop/old.txt"), ["files.delete"])
        self.assertEqual(self.tools_of("move ~/a.txt to ~/Documents"), ["files.move"])

    def test_unknown_asks(self):
        self.assertEqual(self.tools_of("make me happy"), ["ask_user"])


class ValidationTest(unittest.TestCase):
    def test_model_cannot_lower_risk(self):
        steps = _validate([{"tool": "files.delete", "args": {"path": "~/x"}, "risk": "safe"}], "r")
        self.assertEqual(steps[0].risk, "destructive")
        self.assertTrue(steps[0].needs_approval)

    def test_unknown_tool_dropped_and_missing_args_ask(self):
        steps = _validate([{"tool": "rm.rf", "args": {}}, {"tool": "gmail.send", "args": {"to": "a@b.c"}}], "r")
        self.assertEqual([s.tool for s in steps], ["ask_user"])

    def test_llm_plan(self):
        llm = FakeLLM({"summary": "s", "steps": [{"tool": "apps.open", "args": {"app_name": "Notes", "x": 1}}]})
        plan = plan_with_llm("open notes", llm)
        self.assertEqual(plan.steps[0].args, {"app_name": "Notes"})

    def test_parse_json_reply(self):
        self.assertEqual(parse_json_reply('Sure! {"a": 1} hope that helps'), {"a": 1})


class ExecutorTest(unittest.TestCase):
    def test_rejection_stops_plan_and_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make_settings(tmp)
            ctx = Context(s, FakeLLM({}))
            ex = Executor(ctx, lambda step: False, AuditLog(s.home))
            plan = plan_with_rules("write a python script that says hi")
            ex.run(plan)
            self.assertEqual([st.status for st in plan.steps], ["done", "rejected", "skipped"])
            self.assertFalse(any(s.workspace.iterdir()))

    def test_approval_writes_generated_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make_settings(tmp)
            ctx = Context(s, FakeLLM({}))
            ex = Executor(ctx, lambda step: True, AuditLog(s.home))
            plan = plan_with_rules("write a python script that says hi")
            ex.run(plan)
            files = list(s.workspace.iterdir())
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_text(), "print('hi')\n")
            self.assertTrue((s.home / "audit.jsonl").exists())

    def test_dry_run_never_asks(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make_settings(tmp)
            asked = []
            ex = Executor(Context(s), lambda st: asked.append(st) or True, AuditLog(s.home), dry_run=True)
            ex.run(plan_with_rules("delete ~/nothing.txt"))
            self.assertEqual(asked, [])

    def test_delete_goes_to_trash_not_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make_settings(tmp)
            f = Path(tmp) / "old.txt"
            f.write_text("x")
            out = TOOLS["files.delete"].func(Context(s), path=str(f))
            self.assertFalse(f.exists())
            self.assertIn("moved", out)

    def test_paths_outside_root_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make_settings(tmp)
            with self.assertRaises(ToolError):
                _path(Context(s), "/etc/passwd")
            with self.assertRaises(ToolError):
                _path(Context(s), str(Path(tmp) / ".ssh" / "id_rsa"))


if __name__ == "__main__":
    unittest.main()
