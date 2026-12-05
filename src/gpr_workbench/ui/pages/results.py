"""Actual HDF5 scientific plots; synthetic data requires explicit selection."""
from nicegui import ui

from .. import components as c
from ..layout import resize_handle
from ..terms import normalize_result_labels, translate_ui_error
from ..visualizations import signal_figure, synthetic_data
from ...engine.results import read_result, result_csv, processed_archive, experiment_archive


def render(ctx):
    with ui.element("div").classes("results-page"):
        render_workspace(ctx)


def render_workspace(ctx):
    records = [row for row in ctx.services.records() if row["kind"] in {"simulation", "member"}
               and any(attempt["status"] == "completed" for attempt in ctx.services.scheduler.attempts(row["id"]))]
    choices = {row["id"]: row["display_name"] for row in records}
    choices["__demo__"] = "Synthetic Demo"

    def choose_record(event):
        ctx.state.selected_experiment = event.value
        ctx.state.result_attempt = None
        ctx.state.result_channel = None
        ctx.refresh()
    default_choice = next(iter(records), {"id": "__demo__"})["id"]
    selected = ctx.state.selected_experiment if ctx.state.selected_experiment in choices else default_choice
    ctx.state.selected_experiment = selected

    if selected is None:
        c.empty_state("analytics", "Select a Completed Run", "",
                      ("Open Simulations", lambda: ctx.navigate("history")))
        return
    attempt = None
    attempts = []
    load_error = None
    if selected == "__demo__":
        result = {"data": synthetic_data(), "times_ns": [i / 89 * 12 for i in range(90)],
                  "x": [i / 49 * 600 for i in range(50)], "x_label": "Position (mm)",
                  "component": "Amplitude", "unit": "a.u.", "synthetic": True}
    else:
        attempts = [row for row in ctx.services.scheduler.attempts(selected) if row["status"] == "completed"]
        attempt = next((row for row in attempts if row["id"] == ctx.state.result_attempt), attempts[0])
        if ctx.state.result_attempt != attempt["id"]:
            ctx.state.result_channel = None
        ctx.state.result_attempt = attempt["id"]
        try:
            result = normalize_result_labels(read_result(attempt["artifact_path"], ctx.state.result_channel))
        except (ValueError, OSError, KeyError) as exc:
            load_error = translate_ui_error(str(exc))
            result = None

    if load_error is not None:
        with ui.element("div").classes("panel results-toolbar-card"):
            c.select("Dataset", choices, selected, choose_record).classes("results-select-main")
            ui.label(load_error).classes("text-negative small")
            c.button("Download Experiment Archive", lambda: ui.download(experiment_archive(attempt["artifact_path"]),
                                                      "gprmax-experiment.zip"), "download")
        return

    options = {"background": False, "gain_db": 0, "dewow": False, "mute_ns": 0, "invert": False}
    display = {"colormap": "grayscale"}
    layout_mode = {"view": "split"}
    selection = {"trace": len(result["x"]) // 2}
    count, duration = len(result["x"]), result["times_ns"][-1]
    is_dark = ctx.state.theme == "dark"
    prefix = "synthetic-demo" if result["synthetic"] else "gprmax"

    with ui.element("div").classes("panel results-toolbar-card"):
        with ui.element("div").classes("results-source-row"):
            c.select("Dataset", choices, selected, choose_record).classes("results-select-main")
            if attempt is not None:
                def choose_attempt(event):
                    ctx.state.result_attempt, ctx.state.result_channel = event.value, None
                    ctx.refresh()
                c.select("Attempt", {row["id"]: row["created_at"][:19].replace("T", " ") for row in attempts},
                         attempt["id"], choose_attempt).classes("results-select-sub")
                c.select("Receiver / Component", result["channels"], result["channel"],
                         lambda e: (setattr(ctx.state, "result_channel", e.value), ctx.refresh())).classes("results-select-channel")
            with ui.element("div").classes("results-meta-strip"):
                c.badge("Synthetic Demo" if result["synthetic"] else "Raw HDF5",
                        "demo" if result["synthetic"] else "success")
                ui.label(f'{count} trace{"s" if count != 1 else ""} · {len(result["data"])} samples · '
                         f'{result["times_ns"][0]:.3g}–{result["times_ns"][-1]:.3g} ns · {result["unit"]}').classes("results-spec mono")
            with ui.element("div").classes("results-actions-right"):
                c.button("Reset Zoom", lambda: (
                    bchart.run_plot_method("relayout", {"xaxis.autorange": True, "yaxis.range": [duration, result["times_ns"][0]]}),
                    achart.run_plot_method("relayout", {"xaxis.range": [result["times_ns"][0], duration], "yaxis.autorange": True})),
                    "zoom_out_map", "ghost")
                with c.button("Export", icon="download", kind="primary"):
                    with ui.menu().classes("wb-menu"):
                        ui.menu_item("Processed Bundle (.zip)",
                                     lambda: ui.download(processed_archive(result, options), prefix + "-processed.zip"))
                        ui.menu_item("Raw CSV (.csv)",
                                     lambda: ui.download(result_csv(result), prefix + "-original.csv", "text/csv"))
                        ui.separator()
                        ui.menu_item("B-scan (.svg)",
                                     lambda: bchart.run_plot_method("downloadImage", {"format": "svg", "filename": prefix + "-Bscan"}))
                        ui.menu_item("A-scan (.svg)",
                                     lambda: achart.run_plot_method("downloadImage", {"format": "svg", "filename": prefix + "-Ascan"}))
                        if attempt:
                            ui.separator()
                            ui.menu_item("Experiment Archive (.zip)",
                                         lambda: ui.download(experiment_archive(attempt["artifact_path"]), "gprmax-experiment.zip"))
                c.icon_button("science", "Open Simulations", lambda: ctx.navigate("history"))

    def update(key, value):
        options[key] = value
        redraw()

    def set_colormap(mode):
        if display["colormap"] == mode:
            return
        display["colormap"] = mode
        cmap_toggle.refresh()
        redraw()

    def redraw():
        bchart.update_figure(signal_figure("b", selection["trace"], result=result,
                                           dark=is_dark, colormap=display["colormap"], **options))
        achart.update_figure(signal_figure("a", selection["trace"], result=result,
                                           dark=is_dark, colormap=display["colormap"], **options))
        atitle.set_text(f"A-scan · Trace #{selection['trace'] + 1}")
        readout.set_text("Hover to inspect trace & amplitude")
        areadout.set_text(f"Trace {selection['trace'] + 1} of {count}")
        if trace_badge is not None:
            trace_badge.set_text(f"#{selection['trace'] + 1} / {count}")
        pipeline.refresh()

    def select_trace(index):
        index = min(max(int(index), 0), count - 1)
        if index != selection["trace"]:
            selection["trace"] = index
            if trace_slider:
                trace_slider.set_value(index)
            redraw()

    def bhover(event):
        point = event.args
        if point and point.get("z") is not None:
            index = int(point.get("trace") or 1)
            readout.set_text(f"Trace {index} | {result['x_label']}: {point['x']:.3f} | "
                             f"{point['y']:.3f} ns | {point['z']:.6g} {result['unit']}")

    def ahover(event):
        point = event.args
        if point and point.get("y") is not None:
            areadout.set_text(f"Trace {selection['trace'] + 1} | {point['x']:.3f} ns | "
                              f"{point['y']:.6g} {result['unit']}")

    point_event = "(e) => { const p=e.points?.[0]; if(p) emit({x:p.x,y:p.y,z:p.z,trace:p.customdata}); }"

    @ui.refreshable
    def cmap_toggle():
        with ui.element("div").classes("segmented-control"):
            for mode, label in (("grayscale", "Grayscale"), ("seismic", "Bipolar")):
                active = display["colormap"] == mode
                ui.button(label, on_click=lambda m=mode: set_colormap(m), color=None).props(
                    "flat dense no-caps"
                ).classes("segmented-btn active" if active else "segmented-btn")

    @ui.refreshable
    def pipeline():
        with ui.element("div").classes("pipeline-badges"):
            c.badge("Synthetic" if result["synthetic"] else result["component"])
            for key, label in [("dewow", "Dewow"), ("background", "Background Removal"), ("invert", "Inverted")]:
                if options[key]:
                    c.badge(label, "success")
            if options["gain_db"]:
                c.badge(f"Gain +{options['gain_db']} dB", "success")
            if options["mute_ns"]:
                c.badge(f"Mute 0–{options['mute_ns']:g} ns", "success")

    SPLIT_SVGS = {
        "split": (
            '<svg viewBox="0 0 16 14" class="split-glyph" aria-hidden="true">'
            '<rect x="1" y="1" width="14" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.3"/>'
            '<rect x="2.6" y="2.6" width="4.6" height="8.8" rx="1" fill="currentColor" opacity="0.85"/>'
            '<rect x="8.8" y="2.6" width="4.6" height="8.8" rx="1" fill="currentColor" opacity="0.85"/>'
            '</svg>'
        ),
        "b_only": (
            '<svg viewBox="0 0 16 14" class="split-glyph" aria-hidden="true">'
            '<rect x="1" y="1" width="14" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.3"/>'
            '<rect x="2.6" y="2.6" width="5.2" height="8.8" rx="1" fill="currentColor" opacity="0.9"/>'
            '<line x1="9.5" y1="2.5" x2="9.5" y2="11.5" stroke="currentColor" stroke-width="1.1" stroke-opacity="0.35"/>'
            '</svg>'
        ),
        "a_only": (
            '<svg viewBox="0 0 16 14" class="split-glyph" aria-hidden="true">'
            '<rect x="1" y="1" width="14" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.3"/>'
            '<line x1="6.5" y1="2.5" x2="6.5" y2="11.5" stroke="currentColor" stroke-width="1.1" stroke-opacity="0.35"/>'
            '<rect x="8.2" y="2.6" width="5.2" height="8.8" rx="1" fill="currentColor" opacity="0.9"/>'
            '</svg>'
        ),
    }

    def set_view_mode(mode):
        if layout_mode["view"] == mode:
            return
        layout_mode["view"] = mode
        view_toggle.refresh()
        sync_panel_collapse()

    @ui.refreshable
    def view_toggle():
        with ui.element("div").classes("segmented-control view-layout-switch").props('role="group" aria-label="Split view layout"'):
            for mode, label, tip in (
                ("split", "Split View", "Show B-scan and A-scan side by side with a draggable splitter"),
                ("b_only", "B-scan Only", "Hide A-scan and expand B-scan radargram to full width"),
                ("a_only", "A-scan Only", "Hide B-scan and expand A-scan waveform to full width"),
            ):
                active = layout_mode["view"] == mode
                btn = ui.button(on_click=lambda m=mode: set_view_mode(m), color=None).props(
                    f'flat dense no-caps aria-label="{label}" aria-pressed="{str(active).lower()}"'
                ).classes("segmented-btn view-layout-btn active" if active else "segmented-btn view-layout-btn")
                with btn:
                    ui.html(SPLIT_SVGS[mode], sanitize=False)
                    ui.tooltip(tip)

    with ui.element("div").classes("panel processing-panel"):
        with ui.element("div").classes("processing-bar"):
            for key, label, tip in [
                ("background", "Background", "Subtract mean trace across B-scan to suppress horizontal ringing and direct wave"),
                ("dewow", "Dewow", "Remove DC offset / per-trace mean"),
                ("invert", "Invert", "Invert waveform polarity"),
            ]:
                switch = ui.switch(label, on_change=lambda e, k=key: update(k, e.value)).props("dense").tooltip(tip)
                if key == "background" and count == 1:
                    switch.disable()
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.label("Gain").classes("small muted")
                ui.slider(min=0, max=24, step=3, value=0, on_change=lambda e: update("gain_db", e.value)).props(
                    'label aria-label="Display gain (dB)"').style("width:84px")
            ui.number("Mute (ns)", value=0, min=0, max=duration, step=.1,
                      on_change=lambda e: update("mute_ns", e.value or 0)).props(
                          "outlined dense hide-bottom-space").classes("wb-field mute-field").tooltip(
                              "Zero-mute early direct wave from 0 to t (ns)")
            cmap_toggle()
            ui.space()
            pipeline()
            view_toggle()

    def sync_panel_collapse():
        mode = layout_mode["view"]
        show_b = mode in {"split", "b_only"}
        show_a = mode in {"split", "a_only"}
        cls = "results-layout"
        if not show_b:
            cls += " b-collapsed"
        elif not show_a:
            cls += " a-collapsed"
        plots_grid.classes(replace=cls)
        bpanel.set_visibility(show_b)
        apanel.set_visibility(show_a)
        splitter.set_visibility(show_b and show_a)
        ui.timer(0.08, lambda: ui.run_javascript("window.dispatchEvent(new Event('resize'));"), once=True)

    bwidth = ctx.state.layout.get("bscan-width", 60)
    with ui.element("div").classes("results-layout").style(f"--bscan-width:{bwidth}%") as plots_grid:
        with ui.element("div").classes("panel result-panel") as bpanel:
            with ui.element("div").classes("panel-heading result-heading"):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("view_week").classes("muted-icon")
                    ui.label("B-scan Radargram" if count > 1 else "Single-Trace View").classes("panel-title")
                readout = ui.label("Hover to inspect trace & amplitude").classes("hud-readout mono")
            with ui.element("div").classes("result-panel-body") as bbody:
                bchart = ui.plotly(signal_figure("b", selection["trace"], result=result,
                                                 dark=is_dark, colormap=display["colormap"], **options)).classes("interactive-plot bscan-chart")
                bchart.on("plotly_hover", bhover, js_handler=point_event, throttle=.1)
                bchart.on("plotly_unhover", lambda: readout.set_text("Hover to inspect trace & amplitude"))
                bchart.on("plotly_click", lambda e: select_trace(int(e.args.get("trace") or 1) - 1), js_handler=point_event)
        splitter = resize_handle(ctx, "bscan-width", bwidth, 28, 75, "Resize B-scan and A-scan panes",
                                 direction=1, percent=True).classes("results-splitter")
        with ui.element("div").classes("panel result-panel") as apanel:
            with ui.element("div").classes("panel-heading result-heading"):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("show_chart").classes("muted-icon")
                    atitle = ui.label(f"A-scan · Trace #{selection['trace'] + 1}").classes("panel-title")
                areadout = ui.label(f"Trace {selection['trace'] + 1} of {count}").classes("hud-readout mono")
            with ui.element("div").classes("result-panel-body") as abody:
                achart = ui.plotly(signal_figure("a", selection["trace"], result=result,
                                                 dark=is_dark, colormap=display["colormap"], **options)).classes("interactive-plot ascan-chart")
                achart.on("plotly_hover", ahover, js_handler=point_event, throttle=.1)
                achart.on("plotly_unhover", lambda: areadout.set_text(f"Trace {selection['trace'] + 1} of {count}"))
                trace_slider = None
                trace_badge = None
                if count > 1:
                    with ui.element("div").classes("trace-footer"):
                        ui.label("Trace").classes("small muted")
                        trace_slider = ui.slider(min=0, max=count - 1, step=1, value=selection["trace"],
                                                 on_change=lambda e: select_trace(e.value)).props(
                                                     'label aria-label="Select trace index"').classes("flex-1")
                        trace_badge = ui.label(f"#{selection['trace'] + 1} / {count}").classes("draft-pill mono")
