import platform
import shutil
from pathlib import Path

import psutil
from nicegui import ui

from .. import components as c


def render(ctx):
    with ui.element("div").classes("resources-shell"):
        with ui.element("div").classes("page-toolbar"):
            with ui.row().classes("items-center gap-2"):
                c.badge(platform.system() + " · " + platform.machine(), "neutral")
                ui.label(f"Data directory: {ctx.services.data_directory}").classes("small mono muted")
            c.button("Refresh", lambda: values.refresh(), "refresh")

        @ui.refreshable
        def values():
            memory = psutil.virtual_memory()
            directory = ctx.services.data_directory
            while not directory.exists():
                directory = directory.parent
            disk = shutil.disk_usage(directory)
            cpu = psutil.cpu_percent(interval=None)
            with ui.element("div").classes("resource-grid"):
                physical_cores = psutil.cpu_count(logical=False) or "N/A"
                for title, value, percent, description, icon in [
                    ("CPU Load", f"{cpu:.0f}%", cpu / 100,
                     f"{physical_cores} physical cores · {psutil.cpu_count()} logical threads", "memory"),
                    ("System Memory", f"{memory.percent:.0f}%", memory.percent / 100,
                     f"{memory.used/2**30:.1f} GiB used / {memory.total/2**30:.1f} GiB total", "developer_board"),
                    ("Disk Headroom", f"{disk.free/2**30:.0f} GiB", 1 - disk.free / disk.total,
                     f"{(disk.total-disk.free)/2**30:.0f} GiB used / {disk.total/2**30:.0f} GiB total", "storage"),
                ]:
                    with ui.element("div").classes("panel resource-card"):
                        with ui.row().classes("items-center justify-between w-full"):
                            ui.label(title).classes("resource-label")
                            ui.icon(icon).classes("resource-card-icon")
                        ui.label(value).classes("resource-value mono")
                        with ui.element("div").classes("metric-track"):
                            ui.element("div").classes("metric-fill").style(f"width:{min(max(percent * 100, 2), 100):.1f}%")
                        ui.label(description).classes("resource-meta mono")
        values()
        with ui.element("div").classes("panel"):
            c.panel_heading("Solver Engine, Accelerators & Serial Queue", subtitle="Each data directory maintains an exclusive single-worker lock to prevent concurrent RAM/VRAM exhaustion", icon="speed")
            with ui.element("div").classes("panel-body"):
                environment = ctx.services.environment()
                attempts = ctx.services.scheduler.attempts()
                queued = sum(row["status"] == "queued" for row in attempts)
                running = [row for row in attempts if row["status"] in {"building", "running", "postprocessing"}]
                with ui.row().classes("items-center gap-2 flex-wrap"):
                    c.badge(f"gprMax {environment['gprmax_version']} · Worker Ready" if environment["engine_connected"] else "Engine Unavailable",
                            "success" if environment["engine_connected"] else "warning")
                    c.badge(f"Queued {queued} · Active {len(running)} · Max Concurrency 1", "neutral")
                    for backend, installed in environment["gpu_packages"].items():
                        c.badge(f"{backend.upper()} · " + ("Package Installed" if installed else "CPU Default"),
                                "success" if installed else "neutral")
                by_id = {row["id"]: row for row in ctx.services.records()}
                for attempt in running:
                    ui.label(f"Running: {by_id[attempt['record_id']]['display_name']}").classes("small mt-2")
