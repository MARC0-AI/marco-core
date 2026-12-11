"""The tools MARCO can use, each with a fixed risk level.

Risk levels are set here in code. The model only suggests which tool to use;
it can never make a step look safer than this table says.

  safe         runs without asking (reading, opening, drafting)
  confirm      asks y/n first (writing files, quitting apps)
  external     asks y/n first and shows who it reaches (sending mail)
  destructive  asks you to type "yes" (deleting, running code)
"""

from __future__ import annotations

import shutil
import smtplib
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Optional

from marco.config import Settings

SAFE, CONFIRM, EXTERNAL, DESTRUCTIVE = "safe", "confirm", "external", "destructive"
IS_MAC = sys.platform == "darwin"

# Places MARCO will not touch even inside your home folder.
BLOCKED_PARTS = {".ssh", ".gnupg", "Keychains", ".aws", ".marco"}


class ToolError(RuntimeError):
    pass


@dataclass
class Tool:
    name: str
    description: str
    params: dict  # name -> short description
    required: list
    risk: str
    func: Callable[..., str]
    examples: list = field(default_factory=list)


class Context:
    """What tools need at run time: settings, the model, and how to ask you things."""

    def __init__(self, settings: Settings, llm=None, ask: Optional[Callable[[str], str]] = None):
        self.settings = settings
        self.llm = llm
        self.ask = ask or (lambda q: input(f"{q}\n> "))


# ---------- helpers ----------

def _path(ctx: Context, raw: str, must_exist: bool = False) -> Path:
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        p = ctx.settings.workspace / p
    p = p.resolve()
    roots = [ctx.settings.allowed_root, ctx.settings.workspace.expanduser().resolve()]
    if not any(p == r or r in p.parents for r in roots):
        raise ToolError(f"{p} is outside {roots[0]}, so MARCO won't touch it")
    if BLOCKED_PARTS.intersection(p.parts):
        raise ToolError(f"{p} is in a protected folder")
    if must_exist and not p.exists():
        raise ToolError(f"{p} does not exist")
    return p


def _run(cmd: list, timeout: int = 30) -> str:
    if not IS_MAC:
        return f"(not on macOS, so this was skipped) would run: {' '.join(cmd)}"
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise ToolError((out.stderr or out.stdout).strip() or f"exit code {out.returncode}")
    return out.stdout.strip() or "done"


def _osa(script: str) -> str:
    return _run(["osascript", "-e", script])


def _quote_as(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


# ---------- files ----------

def files_list(ctx: Context, path: str = "~") -> str:
    p = _path(ctx, path, must_exist=True)
    entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    shown = [e.name + ("/" if e.is_dir() else "") for e in entries if not e.name.startswith(".")]
    more = f"\n... and {len(shown) - 200} more" if len(shown) > 200 else ""
    return "\n".join(shown[:200]) + more or "(empty)"


def files_read(ctx: Context, path: str) -> str:
    p = _path(ctx, path, must_exist=True)
    text = p.read_text(errors="replace")
    return text[:20000] + ("\n... (cut at 20,000 characters)" if len(text) > 20000 else "")


def files_write(ctx: Context, path: str, content: str) -> str:
    p = _path(ctx, path)
    p.parent.mkdir(parents=True, exist_ok=True)
    note = ""
    if p.exists():
        backups = ctx.settings.home / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        dest = backups / f"{int(time.time())}-{p.name}"
        shutil.copy2(p, dest)
        note = f" (old version saved to {dest})"
    p.write_text(content)
    return f"wrote {len(content)} characters to {p}{note}"


def files_move(ctx: Context, source: str, destination: str) -> str:
    src = _path(ctx, source, must_exist=True)
    dst = _path(ctx, destination)
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise ToolError(f"{dst} already exists, so nothing was moved")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"moved {src} to {dst}"


def files_delete(ctx: Context, path: str) -> str:
    """Moves to the Trash rather than deleting for good, so it can be undone."""
    p = _path(ctx, path, must_exist=True)
    if p == ctx.settings.allowed_root:
        raise ToolError("Refusing to delete your whole home folder")
    if IS_MAC:
        _osa(f'tell application "Finder" to delete POSIX file "{_quote_as(str(p))}"')
        return f"moved {p} to the Trash"
    trash = ctx.settings.home / "trash"
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(trash / f"{int(time.time())}-{p.name}"))
    return f"moved {p} to {trash}"


def files_open(ctx: Context, path: str) -> str:
    p = _path(ctx, path, must_exist=True)
    return _run(["open", str(p)])


# ---------- apps ----------

def apps_open(ctx: Context, app_name: str) -> str:
    return _run(["open", "-a", app_name])


def apps_quit(ctx: Context, app_name: str) -> str:
    return _osa(f'tell application "{_quote_as(app_name)}" to quit')


def apps_run_shortcut(ctx: Context, shortcut_name: str) -> str:
    return _run(["shortcuts", "run", shortcut_name], timeout=120)


# ---------- mail ----------

def gmail_draft(ctx: Context, to: str, subject: str, body: str) -> str:
    """Opens a filled-in Gmail compose window. You press Send yourself."""
    query = urllib.parse.urlencode({"view": "cm", "fs": "1", "to": to, "su": subject, "body": body})
    url = f"https://mail.google.com/mail/?{query}"
    _run(["open", url])
    return f"opened a Gmail draft to {to} with subject '{subject}' in your browser"


def gmail_send(ctx: Context, to: str, subject: str, body: str) -> str:
    s = ctx.settings
    if not (s.gmail_address and s.gmail_app_password):
        raise ToolError(
            "Sending needs GMAIL_ADDRESS and GMAIL_APP_PASSWORD in your .env file. "
            "Until then, ask for a draft instead."
        )
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.gmail_address, to, subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(s.gmail_address, s.gmail_app_password)
        smtp.send_message(msg)
    return f"sent '{subject}' to {to}"


# ---------- code ----------

CODE_SYSTEM = (
    "You write small, working programs. Reply with the code only, no explanation "
    "and no Markdown fences. Add short comments where they help."
)

EXTENSIONS = {"python": "py", "javascript": "js", "node": "js", "bash": "sh", "shell": "sh", "swift": "swift"}


def code_generate(ctx: Context, language: str, task: str) -> str:
    if ctx.llm is None:
        comment = "//" if language in ("javascript", "node", "swift") else "#"
        return (
            f"{comment} TODO: {task}\n"
            f"{comment} MARCO wrote this stub because no language model is running.\n"
            f"{comment} Start Ollama (see README) and ask again for real code.\n"
        )
    code = ctx.llm.complete_text(CODE_SYSTEM, f"Language: {language}\nTask: {task}")
    lines = code.strip().splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines) + "\n"


def code_open_in_vscode(ctx: Context, path: str) -> str:
    p = _path(ctx, path)
    if IS_MAC and shutil.which("code"):
        return _run(["code", str(p)])
    return _run(["open", "-a", "Visual Studio Code", str(p)])


RUNNERS = {".py": [sys.executable], ".js": ["node"], ".sh": ["bash"]}


def code_run(ctx: Context, path: str) -> str:
    p = _path(ctx, path, must_exist=True)
    runner = RUNNERS.get(p.suffix)
    if not runner:
        raise ToolError(f"Don't know how to run {p.suffix} files yet")
    out = subprocess.run(
        runner + [str(p)], capture_output=True, text=True,
        timeout=ctx.settings.code_timeout, cwd=str(p.parent),
    )
    text = (out.stdout + out.stderr).strip()[-4000:]
    return f"exit code {out.returncode}\n{text}" if text else f"exit code {out.returncode}"


# ---------- web and questions ----------

def web_search(ctx: Context, query: str) -> str:
    url = "https://www.google.com/search?" + urllib.parse.urlencode({"q": query})
    _run(["open", url])
    return f"opened a search for '{query}' in your browser"


def ask_user(ctx: Context, question: str) -> str:
    return ctx.ask(question)


# ---------- the registry ----------

TOOLS: dict = {}


def _add(tool: Tool) -> None:
    TOOLS[tool.name] = tool


_add(Tool("files.list", "List what is in a folder", {"path": "folder, e.g. ~/Downloads"}, ["path"], SAFE, files_list))
_add(Tool("files.read", "Read a text file", {"path": "file path"}, ["path"], SAFE, files_read))
_add(Tool("files.open", "Open a file with its default app", {"path": "file path"}, ["path"], SAFE, files_open))
_add(Tool("files.write", "Create or overwrite a text file (old version is backed up)",
          {"path": "file path", "content": "text to write"}, ["path", "content"], CONFIRM, files_write))
_add(Tool("files.move", "Move or rename a file or folder",
          {"source": "current path", "destination": "new path or folder"}, ["source", "destination"], CONFIRM, files_move))
_add(Tool("files.delete", "Move a file or folder to the Trash", {"path": "file path"}, ["path"], DESTRUCTIVE, files_delete))
_add(Tool("apps.open", "Open a Mac app", {"app_name": "e.g. Safari, Notes, Spotify"}, ["app_name"], SAFE, apps_open))
_add(Tool("apps.quit", "Quit a running Mac app", {"app_name": "app name"}, ["app_name"], CONFIRM, apps_quit))
_add(Tool("apps.run_shortcut", "Run one of your macOS Shortcuts", {"shortcut_name": "shortcut name"},
          ["shortcut_name"], CONFIRM, apps_run_shortcut))
_add(Tool("gmail.draft", "Open a filled-in Gmail draft in the browser; you send it yourself",
          {"to": "email address", "subject": "subject line", "body": "message text"}, ["to", "subject", "body"], SAFE, gmail_draft))
_add(Tool("gmail.send", "Send an email from your Gmail right away",
          {"to": "email address", "subject": "subject line", "body": "message text"}, ["to", "subject", "body"], EXTERNAL, gmail_send))
_add(Tool("code.generate", "Write code for a task; the output can be saved with files.write using {{last}}",
          {"language": "python, javascript, bash...", "task": "what the code should do"}, ["language", "task"], SAFE, code_generate))
_add(Tool("code.open_in_vscode", "Open a file or folder in VS Code", {"path": "file or folder path"}, ["path"], SAFE, code_open_in_vscode))
_add(Tool("code.run", "Run a .py, .js or .sh file and show its output", {"path": "script path"}, ["path"], DESTRUCTIVE, code_run))
_add(Tool("web.search", "Open a web search in the browser", {"query": "search words"}, ["query"], SAFE, web_search))
_add(Tool("ask_user", "Ask the user a question when the request is unclear", {"question": "the question"}, ["question"], SAFE, ask_user))


def describe_tools() -> str:
    lines = []
    for t in TOOLS.values():
        params = ", ".join(f"{k}: {v}" for k, v in t.params.items())
        lines.append(f"- {t.name}({params}): {t.description}")
    return "\n".join(lines)
