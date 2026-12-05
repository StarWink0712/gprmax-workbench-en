"""Reviewable tool activity and parameter differences in the existing chat."""

import json

from nicegui import ui

from ..agent.changes import apply
from . import components as c
from .terms import AGENT_TOOL_LABELS


def formatted(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def diff_rows(changes):
    for change in changes:
        with ui.element("div").classes("agent-diff-row"):
            ui.label(change["path"]).classes("mono agent-diff-path")
            ui.label(formatted(change["before"])).classes("agent-diff-before")
            ui.icon("arrow_forward").classes("muted")
            ui.label(formatted(change["after"])).classes("agent-diff-after")


def review_dialog(ctx, proposal):
    with ui.dialog() as dialog, ui.card().classes("wb-dialog agent-review-dialog"):
        with ui.row().classes("w-full items-center"):
            ui.label("Review Parameter Proposal").classes("dialog-title")
            ui.space()
            c.icon_button("close", "Close review", dialog.close)
        count = len(proposal["changes"])
        ui.label(f'Base draft v{proposal["base_version"]} · {count} change{"s" if count != 1 else ""}').classes("small muted")
        ui.label(proposal["explanation"])
        with ui.element("div").classes("agent-diff-list"):
            diff_rows(proposal["changes"])
        with ui.row().classes("dialog-actions"):
            def reject():
                if c.safe_action(lambda: ctx.services.agent_audit.transition(proposal["id"], "rejected"), "Proposal rejected"):
                    dialog.close()
                    ctx.chat.reload()
            def accept():
                if c.safe_action(lambda: apply(ctx.state, ctx.services.agent_audit, proposal["id"]), "Parameters applied"):
                    dialog.close()
                    ctx.refresh()
            c.button("Reject", reject)
            c.button("Apply Changes", accept, "done", "primary")
    dialog.open()


def render_activity(ctx):
    identifier = ctx.state.conversation_id
    if not identifier:
        return
    for row in ctx.services.agent_audit.tools(identifier)[-16:]:
        with ui.expansion(AGENT_TOOL_LABELS.get(row["name"], row["name"]), icon="build").classes("agent-tool-card"):
            c.badge({"running": "Running", "complete": "Completed", "error": "Failed",
                     "cancelled": "Stopped", "interrupted": "Interrupted"}.get(row["status"], row["status"]),
                    "success" if row["status"] == "complete" else "neutral")
            ui.code(formatted({"arguments": row["arguments"], "result": row["result"]})[:10000],
                    language="json").classes("agent-tool-json")
            result = row["result"]
            if isinstance(result, dict) and result.get("record_id"):
                def open_record(r=result):
                    ctx.state.selected_experiment = r["record_id"]
                    ctx.state.selected_attempt = r.get("attempt_id")
                    ctx.navigate("history")
                c.button("Open Experiment", open_record, "science", "ghost")
    for proposal in ctx.services.agent_audit.proposals(identifier):
        with ui.element("div").classes("agent-proposal-card"):
            count = len(proposal["changes"])
            with ui.row().classes("w-full items-center"):
                ui.icon("difference").classes("agent-logo")
                ui.label(f'{count} Parameter Change{"s" if count != 1 else ""}').classes("panel-title")
                status = "Applied" if ctx.state.agent_proposal_id == proposal["id"] else "Applied (Earlier)"
                c.badge({"pending": "Pending Review", "applied": status, "rejected": "Rejected"}[proposal["status"]],
                        "success" if proposal["status"] == "applied" else "neutral")
            ui.label(proposal["explanation"]).classes("small")
            if proposal["status"] == "pending":
                c.button("Review Changes", lambda p=proposal: review_dialog(ctx, p), "difference", "primary")
            else:
                with ui.expansion("View Diff", icon="compare_arrows"):
                    diff_rows(proposal["changes"])
            if proposal["status"] == "applied" and ctx.state.agent_proposal_id == proposal["id"]:
                c.button("Undo Changes", lambda: (ctx.state.undo(), ctx.refresh()), "undo", "ghost")
