"""Local NiceGUI entry point. No simulation is executed in the UI process."""

import argparse
from importlib.resources import files

import psutil
from nicegui import app, ui

from ..stdio import configure_utf8
from .services import WorkbenchServices
from .shell import WorkbenchShell
from .state import WorkbenchState


def main(argv=None):
    configure_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--data-dir")
    args = parser.parse_args(argv)
    services = WorkbenchServices(args.data_dir)
    app.on_startup(services.scheduler.start)
    app.on_startup(services.agent_audit.recover_unfinished)
    app.on_shutdown(services.scheduler.close)
    css = files("gpr_workbench.ui").joinpath("assets/theme.css").read_text("utf-8")
    ui.add_css(css, shared=True)
    psutil.cpu_percent(interval=None)

    @app.get("/health")
    async def health():
        return {"status": "ok", "ui": "0.1", "engine_connected": services.environment()["engine_connected"],
                "active_attempts": len([row for row in services.scheduler.attempts()
                                       if row["status"] in {"queued", "running", "building", "postprocessing"}])}

    @ui.page("/")
    def index():
        ui.colors(primary="#1d56c9", secondary="#526075", accent="#1d56c9", positive="#168263",
                  negative="#c24136", warning="#b86814")
        state = WorkbenchState()
        preferences = services.preferences()
        state.show_agent = bool(preferences.get("show_agent", state.show_agent))
        state.modeling_tab = "agent" if state.show_agent else "parameters"
        state.theme = preferences.get("theme", state.theme)
        state.selected_model = preferences.get("selected_model")
        for key, (minimum, maximum) in {"object-width": (190, 360), "agent-width": (280, 520),
                                        "content-width": (40, 65), "bscan-width": (28, 75)}.items():
            value = preferences.get("layout", {}).get(key)
            if isinstance(value, (int, float)):
                state.layout[key] = max(minimum, min(maximum, value))
        WorkbenchShell(services, state).render()

    ui.run(host=args.host, port=args.port, title="gprMax Workbench",
           language="en-US", reload=False, show=False, dark=False,
           favicon="◈", show_welcome_message=False)


if __name__ in {"__main__", "__mp_main__"}:
    main()
