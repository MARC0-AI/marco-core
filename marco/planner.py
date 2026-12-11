"""Turns a request into a plan: a short list of tool calls.

The model (if one is running) suggests the steps. Every step is then checked
against the tool table: unknown tools are dropped, missing arguments turn the
step into a question, and the risk level always comes from the table.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Optional

from marco.llm import LLMError, Provider
from marco.tools import SAFE, TOOLS, describe_tools

MAX_STEPS = 10


@dataclass
class Step:
    tool: str
    args: dict
    reason: str = ""
    risk: str = SAFE
    status: str = "planned"  # planned, approved, rejected, done, failed, skipped
    output: str = ""

    @property
    def needs_approval(self) -> bool:
        return self.risk != SAFE


@dataclass
class Plan:
    request: str
    summary: str
    source: str  # which provider made it, or "rules"
    steps: list = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


SYSTEM_PROMPT = """You are MARCO, a desktop agent on the user's Mac.
Turn the user's request into a short plan using ONLY these tools:

{tools}

Rules:
- Reply with JSON only: {{"summary": "...", "steps": [{{"tool": "...", "args": {{...}}, "reason": "..."}}]}}
- Use as few steps as possible, at most {max_steps}.
- Use the exact argument names shown. Paths may start with ~.
- To save code you generated, use files.write with "content": "{{{{last}}}}".
- Prefer gmail.draft unless the user clearly says to send the email.
- For new scripts use just a file name (it is saved in the MARCO workspace) unless the user names a folder.
- If something important is missing (like an email address), use ask_user.
- Never invent email addresses or file names the user did not give.
"""


def _validate(raw_steps, request: str) -> list:
    steps = []
    if not isinstance(raw_steps, list):
        raw_steps = []
    for raw in raw_steps[:MAX_STEPS]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("tool", "")).strip()
        tool = TOOLS.get(name)
        if tool is None:
            continue
        args = raw.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        args = {k: str(v) for k, v in args.items() if k in tool.params}
        missing = [r for r in tool.required if not args.get(r)]
        if missing:
            steps.append(Step("ask_user", {"question": f"For '{name}' I still need: {', '.join(missing)}. What should I use?"},
                              "missing details", SAFE))
            continue
        steps.append(Step(name, args, str(raw.get("reason", ""))[:200], tool.risk))
    if not steps:
        steps.append(Step("ask_user", {"question": f"I'm not sure how to do this: '{request}'. Can you say it another way?"},
                          "no usable plan", SAFE))
    return steps


def plan_with_llm(request: str, llm: Provider) -> Plan:
    system = SYSTEM_PROMPT.format(tools=describe_tools(), max_steps=MAX_STEPS)
    data = llm.complete_json(system, request)
    steps = _validate(data.get("steps"), request)
    return Plan(request, str(data.get("summary", ""))[:300], llm.name, steps)


# ---------- the built-in rules, used when no model is running ----------

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PATH = r"(~?/[^\s,]+|\S+\.\w{1,5})"
LANGS = r"(python|javascript|node|bash|shell|swift)"


def _rule_steps(part: str) -> list:
    text = part.strip().rstrip(".")
    low = text.lower()

    email = EMAIL_RE.search(text)
    if email and re.search(r"\b(e-?mail|mail|write to|message)\b", low):
        about = re.search(r"\b(?:about|saying|regarding|that)\b\s+(.+)", text, re.I)
        body = about.group(1) if about else ""
        subject = (body[:60] or "Hello").rstrip()
        tool = "gmail.send" if re.search(r"\bsend\b", low) else "gmail.draft"
        return [{"tool": tool, "args": {"to": email.group(0), "subject": subject, "body": body}, "reason": "email request"}]

    m = re.search(rf"\b(?:write|create|make|generate)\b.*?\b{LANGS}?\s*(?:script|program|code)\b(.*)", low)
    if m:
        lang = m.group(1) or "python"
        if lang == "shell":
            lang = "bash"
        task = m.group(2).strip(" :") or text
        task = re.sub(r"^(that|to|which)\s+", "", task)
        ext = {"python": "py", "javascript": "js", "node": "js", "bash": "sh", "swift": "swift"}[lang]
        slug = "_".join(re.findall(r"[a-z0-9]+", task)[:4]) or "script"
        path = f"{slug}.{ext}"  # relative paths land in the MARCO workspace (~/MARCO)
        return [
            {"tool": "code.generate", "args": {"language": lang, "task": task}, "reason": "write the code"},
            {"tool": "files.write", "args": {"path": path, "content": "{{last}}"}, "reason": "save it"},
            {"tool": "code.open_in_vscode", "args": {"path": path}, "reason": "show it in VS Code"},
        ]

    m = re.search(rf"\brun\b\s+(?:the\s+)?shortcut\s+(.+)", text, re.I)
    if m:
        return [{"tool": "apps.run_shortcut", "args": {"shortcut_name": m.group(1).strip(" '\"")}, "reason": "run shortcut"}]

    m = re.search(rf"\brun\b\s+{PATH}", text, re.I)
    if m:
        return [{"tool": "code.run", "args": {"path": m.group(1)}, "reason": "run the script"}]

    m = re.search(rf"\b(?:list|show)\b.*?\b(?:files|folder|contents)\b.*?\bin\b\s+{PATH}", text, re.I) or \
        re.search(rf"\b(?:list|show)\b\s+(?:the\s+)?{PATH}", text, re.I)
    if m:
        return [{"tool": "files.list", "args": {"path": m.group(1)}, "reason": "list folder"}]

    m = re.search(rf"\bmove\b\s+{PATH}\s+to\s+{PATH}", text, re.I)
    if m:
        return [{"tool": "files.move", "args": {"source": m.group(1), "destination": m.group(2)}, "reason": "move file"}]

    m = re.search(rf"\b(?:delete|remove|trash)\b\s+(?:the\s+file\s+)?{PATH}", text, re.I)
    if m:
        return [{"tool": "files.delete", "args": {"path": m.group(1)}, "reason": "delete file"}]

    m = re.search(rf"\b(?:read|show me)\b\s+{PATH}", text, re.I)
    if m:
        return [{"tool": "files.read", "args": {"path": m.group(1)}, "reason": "read file"}]

    m = re.search(r"\bsearch(?:\s+the\s+web)?\s+for\s+(.+)", text, re.I) or re.search(r"\bgoogle\s+(.+)", text, re.I)
    if m:
        return [{"tool": "web.search", "args": {"query": m.group(1)}, "reason": "web search"}]

    m = re.search(r"\b(?:quit|close)\b\s+(.+)", text, re.I)
    if m:
        return [{"tool": "apps.quit", "args": {"app_name": m.group(1).strip()}, "reason": "quit app"}]

    m = re.search(rf"\bopen\b\s+{PATH}\s*(?:in\s+(?:vs\s*code|vscode))", text, re.I)
    if m:
        return [{"tool": "code.open_in_vscode", "args": {"path": m.group(1)}, "reason": "open in VS Code"}]

    m = re.search(rf"\bopen\b\s+(~?/\S+)", text, re.I)
    if m:
        return [{"tool": "files.open", "args": {"path": m.group(1)}, "reason": "open file"}]

    m = re.search(r"\b(?:open|launch|start)\b\s+(.+)", text, re.I)
    if m:
        name = re.sub(r"^(the\s+)?", "", m.group(1)).replace(" app", "").strip()
        return [{"tool": "apps.open", "args": {"app_name": name}, "reason": "open app"}]

    return []


def plan_with_rules(request: str) -> Plan:
    parts = re.split(r"\s*(?:,\s*then|\bthen\b|;)\s*", request, flags=re.I)
    raw = []
    for part in parts:
        if part.strip():
            raw.extend(_rule_steps(part))
    steps = _validate(raw, request)
    return Plan(request, "Plan from built-in rules (no language model running)", "rules", steps)


def make_plan(request: str, llm: Optional[Provider]) -> Plan:
    if llm is not None:
        try:
            return plan_with_llm(request, llm)
        except LLMError as e:
            plan = plan_with_rules(request)
            plan.summary = f"{llm.name} failed ({e}); used built-in rules instead"
            return plan
    return plan_with_rules(request)
