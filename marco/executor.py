"""Runs a plan step by step, asking before anything that isn't safe."""

from __future__ import annotations

from typing import Callable

from marco.audit import AuditLog
from marco.planner import Plan, Step
from marco.tools import DESTRUCTIVE, TOOLS, Context, ToolError

# An approver gets a step and returns True to allow it.
Approver = Callable[[Step], bool]


def deny_all(step: Step) -> bool:
    return False


def _fill(args: dict, last: str) -> dict:
    return {k: v.replace("{{last}}", last) if isinstance(v, str) else v for k, v in args.items()}


class Executor:
    def __init__(self, ctx: Context, approver: Approver, audit: AuditLog, dry_run: bool = False):
        self.ctx, self.approver, self.audit, self.dry_run = ctx, approver, audit, dry_run

    def run(self, plan: Plan, on_step: Callable[[Step], None] = lambda s: None) -> Plan:
        self.audit.write("plan", id=plan.id, request=plan.request, source=plan.source,
                         steps=[{"tool": s.tool, "args": s.args, "risk": s.risk} for s in plan.steps])
        last = ""
        stopped = False
        for step in plan.steps:
            if stopped:
                step.status = "skipped"
                on_step(step)
                continue

            step.args = _fill(step.args, last)
            if self.dry_run and step.needs_approval:
                step.status = "skipped"
                step.output = "dry run: would ask you first, then run this"
                on_step(step)
                continue

            if step.needs_approval:
                allowed = self.approver(step)
                self.audit.write("approval", plan=plan.id, tool=step.tool, args=step.args, risk=step.risk, allowed=allowed)
                if not allowed:
                    step.status = "rejected"
                    on_step(step)
                    stopped = True  # later steps may depend on this one
                    continue
                step.status = "approved"

            try:
                step.output = TOOLS[step.tool].func(self.ctx, **step.args)
                step.status = "done"
                last = step.output
            except (ToolError, OSError, TypeError, ValueError) as e:
                step.status = "failed"
                step.output = str(e)
                stopped = True
            except Exception as e:  # keep MARCO alive whatever a tool does
                step.status = "failed"
                step.output = f"{type(e).__name__}: {e}"
                stopped = True
            self.audit.write("result", plan=plan.id, tool=step.tool, status=step.status, output=step.output[:1000])
            on_step(step)
        return plan


def needs_typed_yes(step: Step) -> bool:
    return step.risk == DESTRUCTIVE
