"""Terminal interface for MARCO.

  python3 -m marco                      chat with MARCO
  python3 -m marco "open Safari"        do one thing and exit
  python3 -m marco --plan-only "..."    show the plan, run nothing
  python3 -m marco --dry-run "..."      run only the safe steps
  python3 -m marco doctor               check the setup
"""

from __future__ import annotations

import argparse
import os
import sys
import textwrap

from marco import __version__
from marco.audit import AuditLog
from marco.config import load_settings
from marco.executor import Executor, needs_typed_yes
from marco.llm import LLMError, all_providers, pick_provider
from marco.planner import Plan, Step, make_plan
from marco.tools import IS_MAC, TOOLS, Context

USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
COLORS = {"safe": "32", "confirm": "33", "external": "34", "destructive": "31", "dim": "2", "bold": "1"}


def c(text: str, color: str) -> str:
    return f"\033[{COLORS[color]}m{text}\033[0m" if USE_COLOR else text


def show_args(args: dict) -> str:
    parts = []
    for k, v in args.items():
        v = v if len(v) < 70 else v[:67] + "..."
        parts.append(f"{k}={v!r}")
    return ", ".join(parts)


def print_plan(plan: Plan) -> None:
    print(c(f"\nPlan ({plan.source}): {plan.summary}", "bold"))
    for i, s in enumerate(plan.steps, 1):
        badge = c(f"[{s.risk}]", s.risk)
        print(f"  {i}. {s.tool} {badge}  {show_args(s.args)}")
        if s.reason:
            print(c(f"     {s.reason}", "dim"))


def terminal_approver(step: Step) -> bool:
    print(f"\n{c('Needs your OK:', 'bold')} {step.tool} {c('[' + step.risk + ']', step.risk)}")
    for k, v in step.args.items():
        shown = v if len(v) < 400 else v[:400] + "\n... (cut)"
        print(f"  {k}: {textwrap.indent(shown, '    ').lstrip()}")
    if step.risk == "external":
        print(c("  This reaches someone outside your Mac.", "external"))
    try:
        if needs_typed_yes(step):
            answer = input(c("  Type 'yes' to allow, anything else to stop: ", "destructive"))
            return answer.strip().lower() == "yes"
        answer = input("  Allow? [y/N] ")
        return answer.strip().lower() in ("y", "yes")
    except EOFError:
        return False


def print_step(step: Step) -> None:
    marks = {"done": c("done", "safe"), "failed": c("failed", "destructive"), "rejected": c("not allowed", "confirm"),
             "skipped": c("skipped", "dim")}
    print(f"  -> {step.tool}: {marks.get(step.status, step.status)}")
    if step.output and step.tool not in ("code.generate",):
        print(textwrap.indent(step.output.strip()[:2000], "     "))
    elif step.output:
        print(c(f"     ({len(step.output.splitlines())} lines of code written)", "dim"))


def doctor(settings) -> int:
    print(f"MARCO {__version__}")
    print(f"macOS: {'yes' if IS_MAC else 'no (desktop tools will be skipped)'}")
    for p in all_providers(settings):
        state = "ready" if p.available() else "not available"
        print(f"  {p.name:<11} {state}")
    chosen = pick_provider(settings)
    print(f"Using: {chosen.name if chosen else 'built-in rules (no model running)'}")
    if chosen is None:
        print("Tip: install Ollama and run `ollama pull " + settings.ollama_model + "` for real planning.")
    print(f"Workspace for new code: {settings.workspace}")
    print(f"Audit log: {settings.home / 'audit.jsonl'}")
    print(f"Gmail sending: {'set up' if settings.gmail_app_password else 'not set up (drafts still work)'}")
    return 0


def handle(request: str, settings, llm, executor: Executor, plan_only: bool) -> None:
    plan = make_plan(request, llm)
    print_plan(plan)
    if plan_only:
        return
    print()
    executor.run(plan, on_step=print_step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="marco", description="MARCO, your desktop agent")
    ap.add_argument("request", nargs="*", help="what MARCO should do (leave empty to chat)")
    ap.add_argument("--plan-only", action="store_true", help="show the plan and stop")
    ap.add_argument("--dry-run", action="store_true", help="run safe steps only, skip anything that needs approval")
    ap.add_argument("--provider", help="auto, ollama, groq, openrouter or offline")
    args = ap.parse_args(argv)

    if args.provider:
        os.environ["MARCO_PROVIDER"] = args.provider
    settings = load_settings()
    if args.dry_run:
        settings.dry_run = True
    settings.home.mkdir(parents=True, exist_ok=True)
    settings.workspace.mkdir(parents=True, exist_ok=True)

    if args.request == ["doctor"]:
        return doctor(settings)

    try:
        llm = pick_provider(settings)
    except LLMError as e:
        print(e)
        return 2
    ctx = Context(settings, llm)
    executor = Executor(ctx, terminal_approver, AuditLog(settings.home), dry_run=settings.dry_run)

    if args.request:
        handle(" ".join(args.request), settings, llm, executor, args.plan_only)
        return 0

    brain = llm.name if llm else "built-in rules"
    print(c(f"MARCO {__version__}", "bold") + c(f"  (thinking with: {brain}; type 'help' or 'quit')", "dim"))
    while True:
        try:
            request = input(c("\nmarco> ", "bold")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not request:
            continue
        if request in ("quit", "exit", ":q"):
            return 0
        if request == "help":
            print("Ask in plain words, e.g. 'open Spotify' or 'write a python script that renames my screenshots'.")
            print("Other commands: tools, log, doctor, quit")
            continue
        if request == "tools":
            for t in TOOLS.values():
                print(f"  {t.name:<20} {c(t.risk, t.risk):<12} {t.description}")
            continue
        if request == "log":
            for r in AuditLog(settings.home).tail(15):
                print(f"  {r['time']} {r['event']:<8} {r.get('tool') or r.get('request', '')}")
            continue
        if request == "doctor":
            doctor(settings)
            continue
        try:
            handle(request, settings, llm, executor, args.plan_only)
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    raise SystemExit(main())
