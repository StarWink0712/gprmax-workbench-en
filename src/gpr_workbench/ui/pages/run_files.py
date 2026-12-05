"""File operations for one execution attempt."""

from nicegui import ui

from .. import components as c
from ..terms import ARTIFACT_KIND_LABELS, STATUS_LABELS
from ...engine.scheduler import ACTIVE


def _file_size(size):
    for suffix in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or suffix == "GiB":
            return f"{size:.1f} {suffix}" if suffix != "B" else f"{size} B"
        size /= 1024


def format_bytes(size: int) -> str:
    for suffix in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or suffix == "GiB":
            return f"{size:.1f} {suffix}" if suffix != "B" else f"{size} B"
        size /= 1024
    return f"{size:.1f} GiB"


def open_files(ctx, record, on_change=None):
    if record["kind"] == "collection":
        _open_collection_files(ctx, record, on_change=on_change)
        return
    attempts = ctx.services.scheduler.attempts(record["id"])
    if not attempts:
        ui.notify("This simulation has not generated any execution artifacts yet.", position="top")
        return
    dirty = {"changed": False}
    with ui.dialog() as dialog, ui.card().classes("wb-dialog run-files-dialog"):
        if on_change:
            dialog.on("hide", lambda: on_change() if dirty["changed"] else None)
        with ui.row().classes("w-full items-center"):
            ui.label(f'Output Files · {record["display_name"]}').classes("dialog-title")
            ui.space()
            c.icon_button("close", "Close output files", dialog.close)
        choices = {
            attempt["id"]: f'Attempt #{index} · {attempt["created_at"][:16].replace("T", " ")}'
            for index, attempt in reversed(list(enumerate(reversed(attempts), start=1)))
        }
        selection = c.select("Attempt", choices, attempts[0]["id"], lambda _: files.refresh()).classes("w-full")

        @ui.refreshable
        def files():
            attempt_id = selection.value
            attempt = ctx.services.scheduler.get(attempt_id)
            can_change = attempt["status"] not in ACTIVE
            outputs = c.safe_action(lambda: ctx.services.run_files(record["id"], attempt_id))
            trash = c.safe_action(lambda: ctx.services.run_files(record["id"], attempt_id, trash=True))
            if outputs is None or trash is None:
                return
            total_count = len(outputs) + len(trash)
            total_size = sum(item["size"] for item in outputs) + sum(item["size"] for item in trash)
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                c.badge(STATUS_LABELS.get(attempt["status"], attempt["status"]))
                ui.label(f"{total_count} file{'s' if total_count != 1 else ''} · {format_bytes(total_size)}").classes("small muted mono")
                ui.space()
                c.button(
                    "Reveal Folder",
                    lambda: c.safe_action(
                        lambda: ctx.services.reveal_attempt_directory(record["id"], attempt_id),
                        "Opened folder in system file manager",
                    ),
                    "folder_open",
                ).tooltip("Reveal output directory in Finder / File Explorer")
                if can_change and (outputs or trash):
                    def ask_clear_attempt():
                        with ui.dialog() as ask, ui.card().classes("wb-dialog"):
                            ui.label("Clear Attempt Output Files?").classes("dialog-title")
                            ui.label("Permanently deletes all .h5, .out, .vtkhdf, and snapshot files for this attempt to reclaim disk space (solver logs and frozen scene config are preserved).").classes("small muted")
                            with ui.row().classes("dialog-actions"):
                                c.button("Cancel", ask.close)
                                def run_clear():
                                    removed = c.safe_action(
                                        lambda: ctx.services.purge_attempt_outputs(record["id"], attempt_id),
                                        "Attempt output files cleared",
                                    )
                                    if removed is not None:
                                        dirty["changed"] = True
                                        ask.close()
                                        files.refresh()
                                c.button("Delete Permanently", run_clear, "delete_forever", "warning")
                        ask.open()
                    c.button("Clear Files", ask_clear_attempt, "cleaning_services", "warning")
                c.icon_button("refresh", "Refresh file list", files.refresh)

            def change(row, action):
                res = c.safe_action(lambda: ctx.services.change_run_file(
                    record["id"], attempt_id, row["name"], action))
                if res:
                    dirty["changed"] = True
                return res

            def confirm(row, action):
                purging = action in {"purge", "delete"}
                with ui.dialog() as ask, ui.card().classes("wb-dialog"):
                    ui.label("Permanently Delete File?" if purging else "Move File to Trash?").classes("dialog-title")
                    ui.label(row["name"]).classes("mono small run-file-name")
                    if not purging and row["kind"] == "single_trace" and not any(
                            item["kind"] == "merged_bscan" for item in outputs):
                        ui.label("No merged bscan.out exists for this attempt; moving this file will omit the trace in Results.").classes("small")
                    if not purging and row["kind"] == "merged_bscan":
                        ui.label("After moving bscan.out, Results can only read remaining per-trace .h5 files.").classes("small")
                    with ui.row().classes("dialog-actions"):
                        c.button("Cancel", ask.close)
                        def finish():
                            if change(row, action):
                                ask.close()
                                files.refresh()
                        c.button("Delete Permanently" if purging else "Move to Trash", finish,
                                 "delete_forever" if purging else "delete_outline",
                                 "warning" if purging else "secondary")
                ask.open()

            def rows(items, recycled=False):
                for row in items:
                    with ui.element("div").classes("run-file-row"):
                        with ui.column().classes("gap-0 run-file-name"):
                            ui.label(row["name"]).classes("mono small")
                            ui.label(ARTIFACT_KIND_LABELS.get(row["kind"], row["kind"])).classes("small muted")
                        ui.label(format_bytes(row["size"])).classes("small muted mono")
                        if can_change:
                            with ui.row().classes("gap-0 no-wrap"):
                                if recycled:
                                    c.icon_button("restore", f'Restore {row["name"]}',
                                                  lambda r=row: change(r, "restore") and files.refresh())
                                    c.icon_button("delete_forever", f'Permanently delete {row["name"]}',
                                                  lambda r=row: confirm(r, "purge"))
                                else:
                                    c.icon_button("delete_outline", f'Move {row["name"]} to trash',
                                                  lambda r=row: confirm(r, "trash"))
                                    c.icon_button("delete_forever", f'Permanently delete {row["name"]}',
                                                  lambda r=row: confirm(r, "delete"))

            with ui.column().classes("w-full gap-0 run-file-list"):
                if not outputs:
                    ui.label("No active output files.").classes("small muted")
                rows(outputs)
            if trash:
                with ui.expansion(f"Trash · {len(trash)}", icon="delete_outline").classes("w-full"):
                    rows(trash, recycled=True)

        files()
    dialog.open()


def _open_collection_files(ctx, record, on_change=None):
    with ctx.services.store() as store:
        members = store.list_records(parent_id=record["id"])
    dirty = {"changed": False}
    with ui.dialog() as dialog, ui.card().classes("wb-dialog run-files-dialog"):
        if on_change:
            dialog.on("hide", lambda: on_change() if dirty["changed"] else None)
        with ui.row().classes("w-full items-center"):
            ui.label(f'Sweep Output Files · {record["display_name"]}').classes("dialog-title")
            ui.space()
            c.icon_button("close", "Close file manager", dialog.close)

        @ui.refreshable
        def body():
            by_id = {row["id"]: row for row in ctx.services.records()}
            total_bytes = sum(by_id[m["id"]]["storage_bytes"] for m in members if m["id"] in by_id)
            total_files = sum(by_id[m["id"]]["output_file_count"] for m in members if m["id"] in by_id)
            with ui.row().classes("w-full items-center"):
                ui.label(f"{len(members)} members · {total_files} file{'s' if total_files != 1 else ''} · {format_bytes(total_bytes)}").classes("small muted mono")
                ui.space()
                if total_files > 0:
                    def clear_all():
                        removed = c.safe_action(lambda: ctx.services.purge_record_outputs(record["id"]), "Cleared all sweep output files")
                        if removed is not None:
                            dirty["changed"] = True
                            body.refresh()
                    c.button("Clear All Outputs", clear_all, "delete_forever", "warning")
            with ui.column().classes("w-full gap-0 run-file-list"):
                for member in members:
                    info = by_id.get(member["id"], member)
                    with ui.element("div").classes("run-file-row"):
                        with ui.column().classes("gap-0 run-file-name"):
                            ui.label(member["display_name"]).classes("small")
                            fcount = info.get("output_file_count", 0)
                            ui.label(f'{fcount} file{"s" if fcount != 1 else ""}').classes("small muted")
                        ui.label(format_bytes(info.get("storage_bytes", 0))).classes("small muted mono")
                        btn = c.icon_button("folder_open", f'Manage files for {member["display_name"]}',
                                            lambda m=info: open_files(ctx, m, on_change=lambda: (dirty.update(changed=True), body.refresh())))
                        if not info.get("attempt"):
                            btn.disable()

        body()
    dialog.open()
