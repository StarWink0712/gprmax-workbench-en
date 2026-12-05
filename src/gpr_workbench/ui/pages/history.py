"""Record-bound queue controls and logs from individual execution attempts."""
import json
from pathlib import Path

from nicegui import ui

from .. import components as c
from ..terms import STATUS_LABELS, translate_ui_error
from .run_files import format_bytes, open_files
from ...engine.scheduler import ACTIVE


def render(ctx):
    with ui.element("div").classes("history-page"):
        render_workspace(ctx)


def status_badge(record):
    status = record["execution_status"]
    c.badge(STATUS_LABELS.get(status, status), "success" if status == "completed" else
            "warning" if status in ACTIVE else "neutral")
    attempt = record.get("attempt")
    if attempt and status in ACTIVE:
        total_cases = attempt["total_cases"]
        ui.label(f'{attempt["completed_cases"]}/{total_cases} trace{"s" if total_cases != 1 else ""} · {attempt["progress"]:.0%}').classes("record-sub")
        eta = attempt["eta_seconds"]
        ui.label(f"ETA {eta:.0f} s" if eta is not None and status == "running" else
                 "Queued for worker" if status == "queued" else
                 "Estimating ETA" if status in {"building", "running"} else "").classes("record-sub")


def execution_controls(ctx, record, *, compact=False, refresh=None):
    scope = f'data-experiment-id="{record["id"]}"'
    status = record["execution_status"]

    def action(value):
        result = c.safe_action(lambda: ctx.services.execute(record["id"], value),
                               "Queued for execution" if value == "start" else "Pause scheduled after current trace" if value == "pause" else "Cancellation requested")
        if result is not None:
            ctx.state.selected_experiment = record["id"]
            ctx.state.selected_attempt = None
            if refresh:
                refresh()

    is_rerun = status in {"completed", "failed", "cancelled", "interrupted"}
    short_text = "Resume" if status == "paused" else "Rerun" if is_rerun else "Run"
    long_text = "Resume Run" if status == "paused" else "Rerun Experiment" if is_rerun else "Run Experiment"
    btn_kind = "secondary" if (compact and is_rerun) else "primary"
    start = c.button(short_text if compact else long_text, lambda: action("start"),
                     "replay" if is_rerun else "play_arrow", btn_kind).props(scope + ' data-action="start"')
    if status in ACTIVE - {"paused"}:
        start.disable()
    if record["kind"] == "collection" or (record.get("attempt") or {}).get("total_cases", 1) > 1:
        pause = c.button("Pause", lambda: action("pause"), "pause").props(scope + ' data-action="pause"')
        if status not in {"queued", "building", "running", "postprocessing"}:
            pause.disable()
        with pause:
            ui.tooltip("Pause after current trace completes; resume continues from the next trace")
    if status in ACTIVE:
        c.button("Cancel", lambda: action("cancel"), "stop", "ghost").props(scope + ' data-action="cancel"')


def render_workspace(ctx):
    current = {"kind": "simulation", "query": ""}

    def select_log(record):
        ctx.state.selected_experiment = record["id"]
        ctx.state.selected_attempt = None
        logs.refresh()

    def refresh():
        records.refresh()
        logs.refresh()

    def confirm_delete_record(record):
        with ui.dialog() as ask, ui.card().classes("wb-dialog"):
            ui.label("Delete Simulation Record & Files?").classes("dialog-title")
            ui.label(record["display_name"]).classes("panel-title")
            ui.label("Permanently deletes this record together with all output files and solver logs in its artifact directory. Saved model drafts are unaffected.").classes("small muted")
            with ui.row().classes("dialog-actions"):
                c.button("Cancel", ask.close)
                def do_delete():
                    deleted_ids = c.safe_action(lambda: ctx.services.delete_record(record["id"]), "Simulation record and files deleted")
                    if deleted_ids:
                        if ctx.state.selected_experiment in deleted_ids:
                            ctx.state.selected_experiment = None
                            ctx.state.selected_attempt = None
                            ctx.state.result_attempt = None
                            ctx.state.result_channel = None
                        ask.close()
                        refresh()
                c.button("Delete Permanently", do_delete, "delete_forever", "warning")
        ask.open()

    @ui.refreshable
    def records():
        rows = ctx.services.records(current["kind"], current["query"])
        with ui.element("div").classes("panel history-table-panel"):
            with ui.element("div").classes("history-header"):
                for title, cls in [("Experiment", ""), ("Status", "history-status"),
                                   ("Artifacts", "history-files"),
                                   ("Created (UTC)", "history-date"), ("Actions", "")]:
                    ui.label(title).classes(cls)
            if not rows:
                c.empty_state("science", "No Simulation Runs Yet", "",
                              ("Stage Current Model", ctx.experiment_dialog))
            else:
                with ui.element("div").classes("history-list"):
                    for record in rows:
                        file_count = record.get("output_file_count", 0)
                        storage_bytes = record.get("storage_bytes", 0)
                        with ui.element("div").classes("history-row").props(f'data-experiment-id="{record["id"]}"'):
                            with ui.row().classes("items-center no-wrap gap-3"):
                                with ui.element("div").classes("record-icon"):
                                    ui.icon("folder_copy" if record["kind"] == "collection" else "science")
                                with ui.column().classes("gap-0"):
                                    ui.label(record["display_name"]).classes("record-name")
                            with ui.element("div").classes("history-status"):
                                status_badge(record)
                            with ui.element("div").classes("history-files"):
                                if file_count:
                                    ui.label(f"{format_bytes(storage_bytes)} · {file_count} file{'s' if file_count != 1 else ''}").classes("small mono")
                                else:
                                    ui.label("No outputs").classes("small muted")
                            ui.label(record["created_at"][:16].replace("T", " ")).classes("small muted mono history-date")
                            with ui.row().classes("experiment-actions no-wrap"):
                                execution_controls(ctx, record, compact=True, refresh=refresh)
                                file_btn = c.icon_button("folder_open", "Manage output files",
                                                         lambda r=record: open_files(ctx, r, on_change=refresh))
                                if not record.get("attempt") and not record.get("member_attempts"):
                                    file_btn.disable()
                                c.icon_button("terminal", "View solver logs", lambda r=record: select_log(r))
                                c.icon_button("open_in_new", "Experiment details", lambda r=record: show_detail(ctx, r, refresh))
                                if record["execution_status"] == "completed" and record["kind"] != "collection":
                                    c.icon_button("analytics", "Open in Results",
                                                  lambda r=record: (setattr(ctx.state, "selected_experiment", r["id"]),
                                                                    ctx.navigate("results")))
                                c.icon_button("drive_file_rename_outline", "Rename experiment", lambda r=record: c.name_dialog(
                                    "Rename Experiment", r["display_name"], lambda name: rename(r, name)))
                                del_btn = c.icon_button("delete_outline", "Delete record and files",
                                                        lambda r=record: confirm_delete_record(r))
                                if record["execution_status"] in ACTIVE:
                                    del_btn.disable()

    def rename(record, name):
        result = ctx.services.rename(record, name)
        refresh()
        return result

    def change_kind(kind):
        current["kind"] = kind
        kind_tabs.refresh()
        records.refresh()

    @ui.refreshable
    def logs():
        rows = [row for row in ctx.services.records() if row["kind"] in {"simulation", "member"}]
        selected = ctx.state.selected_experiment
        state = {"attempt": None, "query": "", "paused": False, "text": None}
        attempts = ctx.services.scheduler.attempts(selected) if selected else []
        with ui.element("section").classes("panel management-logs").props('aria-label="Solver logs"'):
            with ui.element("div").classes("management-log-header"):
                ui.icon("terminal").classes("muted-icon")
                ui.label("Solver Logs").classes("panel-title")
            with ui.element("div").classes("management-log-toolbar"):
                c.select("Experiment / Member", {row["id"]: row["display_name"] for row in rows}, selected,
                         lambda e: (setattr(ctx.state, "selected_experiment", e.value), logs.refresh())).classes("log-experiment-select")
                if attempts:
                    state["attempt"] = next((row["id"] for row in attempts
                                             if row["id"] == ctx.state.selected_attempt), attempts[0]["id"])
                    ctx.state.selected_attempt = state["attempt"]
                    attempt_select = c.select(
                        "Attempt", {row["id"]: f'{row["created_at"][:19]} · {STATUS_LABELS.get(row["status"], row["status"])}'
                                     for row in attempts}, state["attempt"],
                        lambda e: (state.update(attempt=e.value, text=None),
                                   setattr(ctx.state, "selected_attempt", e.value), update_log()))
                search = c.text_input("Filter logs", callback=lambda e: (state.update(query=e.value, text=None), update_log()),
                                      placeholder="Keyword").classes("log-search")
                if not attempts:
                    search.disable()
                ui.switch("Pause scroll", on_change=lambda e: state.update(paused=e.value)).classes("small log-pause-switch")
                download = c.icon_button("download", "Download full solver.log",
                                        lambda: ui.download(str(Path(ctx.services.scheduler.get(
                                            state["attempt"])["artifact_path"]) / "solver.log"), "solver.log"))
                if not attempts:
                    download.disable()
            if not attempts:
                ui.label("No logs recorded yet." if selected else "Select an experiment to inspect solver logs.").classes("management-log-empty")
            else:
                output = ui.log(max_lines=1200).classes("w-full mono").style("height:240px; font-size:13px")

                def update_log():
                    options = {row["id"]: f'{row["created_at"][:19]} · {STATUS_LABELS.get(row["status"], row["status"])}'
                               for row in ctx.services.scheduler.attempts(selected)}
                    if attempt_select.options != options:
                        attempt_select.set_options(options)
                    if state["paused"]:
                        return
                    text = ctx.services.scheduler.logs(state["attempt"], state["query"])
                    if text != state["text"]:
                        output.clear()
                        output.push(text)
                        state["text"] = text
                update_log()
                ui.timer(1, update_log)

    @ui.refreshable
    def kind_tabs():
        with ui.element("div").classes("segmented-control"):
            for key, label in (("simulation", "Single Runs"), ("collection", "Parameter Sweeps")):
                active = current["kind"] == key
                ui.button(label, on_click=lambda k=key: change_kind(k), color=None).props(
                    "flat dense no-caps"
                ).classes("segmented-btn active" if active else "segmented-btn")

    with ui.element("div").classes("page-toolbar"):
        with ui.element("div").classes("tabs-row"):
            kind_tabs()
            c.text_input("Filter runs", "", lambda e: (current.update(query=e.value), records.refresh()),
                         "Search by name").style("width:250px")
        c.button("Stage Experiment", ctx.experiment_dialog, "add", "primary")
    with ui.element("div").classes("history-records"):
        records()
    logs()
    last = {"signature": None}

    def poll():
        attempts = ctx.services.scheduler.attempts()
        signature = [(a["id"], a["status"], round(a["progress"], 2)) for a in attempts]
        if signature != last["signature"]:
            records.refresh()
            if [item[0] for item in signature] != [item[0] for item in last["signature"] or []]:
                logs.refresh()
            last["signature"] = signature
    ui.timer(1, poll)


def show_detail(ctx, record, refresh=None):
    # Re-read status when opening; the list row may have been rendered before completion.
    record = next(row for row in ctx.services.records() if row["id"] == record["id"])
    with ctx.services.store() as store:
        revision = store.revision(record["revision_id"])
        members = store.list_records(parent_id=record["id"]) if record["kind"] == "collection" else []
    with ui.dialog() as dialog, ui.card().classes("wb-dialog experiment-detail").props(
            f'data-experiment-id="{record["id"]}"').style("width:760px"):
        with ui.row().classes("w-full items-center"):
            ui.label(record["display_name"]).classes("dialog-title")
            ui.space()
            c.icon_button("close", "Close experiment details", dialog.close)
        status_badge(record)
        with ui.row().classes("detail-execution-actions"):
            execution_controls(ctx, record, refresh=lambda: (dialog.close(), refresh() if refresh else None))
        attempt = record.get("attempt")
        if attempt:
            c.button("Manage Output Files", lambda: open_files(ctx, record, on_change=refresh), "folder_open")
            if attempt["error"]:
                ui.label(translate_ui_error(attempt["error"])).classes("text-negative")
            with ui.expansion("Attempt Solver Log", icon="terminal", value=True).classes("w-full detail-logs"):
                output = ui.code(ctx.services.scheduler.logs(attempt["id"]), language="text").classes("w-full").style(
                    "max-height:280px; overflow:auto")
                timer = ui.timer(1, lambda: output.set_content(ctx.services.scheduler.logs(attempt["id"])))
                dialog.on("hide", timer.deactivate)
                c.button("Download Raw Log", lambda: ui.download(
                    str(Path(attempt["artifact_path"]) / "solver.log"), "solver.log"), "download")
        if members:
            ui.label(f"Sweep Members · {len(members)}").classes("panel-title")
            by_id = {row["id"]: row for row in ctx.services.records()}
            for member in members:
                with ui.row().classes("w-full items-center"):
                    ui.label(member["display_name"]).classes("small")
                    status_badge(by_id[member["id"]])
                    c.icon_button("terminal", "Inspect member log",
                                  lambda r=member: (setattr(ctx.state, "selected_experiment", r["id"]),
                                                    dialog.close(), refresh() if refresh else None))
                    if by_id[member["id"]]["execution_status"] == "completed":
                        c.icon_button("analytics", "Open member in Results",
                                      lambda r=member: (setattr(ctx.state, "selected_experiment", r["id"]),
                                                        dialog.close(), ctx.navigate("results")))
                    if by_id[member["id"]]["attempt"]:
                        c.icon_button("folder_open", f'Output files for {member["display_name"]}',
                                      lambda r=by_id[member["id"]]: open_files(ctx, r, on_change=refresh))
        with ui.expansion("Frozen Scene Configuration", icon="data_object").classes("w-full"):
            ui.code(json.dumps(revision["scene"], ensure_ascii=False, indent=2), language="json").classes("w-full small")

        def open_configuration():
            def open_tab():
                ctx.add_model_tab(revision["scene"], revision)
                dialog.close()
                ctx.navigate("modeling")
            c.safe_action(open_tab)
        with ui.row().classes("dialog-actions"):
            c.button("Export JSON", lambda: ui.download(json.dumps(revision["scene"], ensure_ascii=False, indent=2).encode(),
                                                   "experiment-scene.json", "application/json"), "download")
            c.button("Open as Draft", open_configuration, "edit", "primary")
    dialog.open()
