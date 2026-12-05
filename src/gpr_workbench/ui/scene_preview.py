"""Shared interactive planar and 3D views for both workspaces."""

from copy import deepcopy

from nicegui import ui

from .scene_geometry import (
    DEFAULT_CAMERA, XY_CAMERA, collapsed_axes, infinite_axis, normalize_camera,
    scene_figure, scene_figure_2d,
)


class ScenePreview:
    def __init__(self, ctx, *, selected=None, css_class="scene-3d", on_select=None):
        self.ctx, self.selected = ctx, selected
        figure = self.figure()
        self._signature = self.signature(figure)
        label = "2D" if ctx.state.preview_mode == "2d" else "3D"
        self.chart = ui.plotly(figure).classes(css_class).props(
            f'role="group" aria-label="{label} scene viewport"')
        self.chart.on("plotly_relayout", self.camera_changed)
        if on_select is not None:
            def select(event):
                on_select(event.args)

            self.chart.on("pointerdown.capture", select, js_handler="""(down) => {
                if (down.button !== 0 || !down.isPrimary) return;
                const host = down.currentTarget;
                const plot = host.matches('.js-plotly-plot') ? host : host.querySelector('.js-plotly-plot');
                const layout = plot?._fullLayout, x = layout?.xaxis, y = layout?.yaxis;
                if (!x || !y) return;
                const listeners = new AbortController();
                const options = {capture: true, signal: listeners.signal};
                // Plotly may release the pointer on its drag cover outside the chart.
                window.addEventListener('pointercancel', () => listeners.abort(), options);
                window.addEventListener('pointerup', up => {
                    if (up.pointerId !== down.pointerId) return;
                    listeners.abort();
                    if (!plot.isConnected || Math.hypot(up.clientX-down.clientX, up.clientY-down.clientY) > 4) return;
                    const bounds = plot.getBoundingClientRect();
                    const px = up.clientX - bounds.left - x._offset;
                    const py = up.clientY - bounds.top - y._offset;
                    if (px < 0 || py < 0 || px > x._length || py > y._length) return;
                    const dx = x.p2l(px), dy = y.p2l(py);
                    // Match the topmost visible polygon, including faces with no nearby vertices.
                    for (const trace of [...plot.data].reverse()) {
                        if (!trace.meta?.object_id || trace.visible === false || trace.visible === 'legendonly') continue;
                        let inside = false;
                        for (let i = 0, j = trace.x.length - 1; i < trace.x.length; j = i++) {
                            const xi = trace.x[i], xj = trace.x[j], yi = trace.y[i], yj = trace.y[j];
                            if ((yi > dy) !== (yj > dy) && dx < (xj-xi) * (dy-yi) / (yj-yi) + xi) inside = !inside;
                        }
                        if (inside) { emit(trace.meta.object_id); return; }
                    }
                }, options);
            }""")

    def figure(self):
        state = self.ctx.state
        revision = f"{state.draft_id}:{state.preview_mode}"
        if state.preview_mode == "2d":
            return scene_figure_2d(state.scene, self.selected, revision=revision, dark=state.theme == "dark")
        return scene_figure(state.scene, self.selected,
                            span_mm=state.preview_span_mm, camera=state.preview_camera,
                            revision=revision, dark=state.theme == "dark")

    @staticmethod
    def signature(figure):
        camera = figure["layout"].get("scene", {}).get("camera")
        return (collapsed_axes(camera) if camera else (),
                tuple(tuple(trace["textposition"]) for trace in figure["data"]
                      if trace.get("meta", {}).get("role")))

    def camera_changed(self, event):
        if self.ctx.state.preview_mode != "3d" or not isinstance(event.args, dict):
            return
        camera = event.args.get("scene.camera", event.args.get("camera"))
        if camera is None and any(key.startswith("scene.camera.") for key in event.args):
            camera = deepcopy(self.ctx.state.preview_camera or DEFAULT_CAMERA)
            for key, value in event.args.items():
                if key.startswith("scene.camera."):
                    parts = key[len("scene.camera."):].split(".")
                    target = camera
                    for part in parts[:-1]:
                        target = target.setdefault(part, {})
                    target[parts[-1]] = value
        if isinstance(camera, dict):
            normalized = normalize_camera(camera)
            self.ctx.state.preview_camera = normalized
            figure = self.figure()
            signature = self.signature(figure)
            if signature != self._signature:
                self._signature = signature
                self.chart.update_figure(figure)
            elif any(key in camera and camera[key] != normalized[key]
                     for key in ("eye", "up", "projection")):
                self.chart.run_plot_method("relayout", {"scene.camera": normalized})

    def update(self):
        figure = self.figure()
        self._signature = self.signature(figure)
        self.chart.props(f'aria-label="{"2D" if self.ctx.state.preview_mode == "2d" else "3D"} scene viewport"')
        self.chart.update_figure(figure)

    def reset(self):
        if self.ctx.state.preview_mode == "2d":
            layout = self.figure()["layout"]
            self.chart.run_plot_method("relayout", {
                "xaxis.range": layout["xaxis"]["range"], "yaxis.range": layout["yaxis"]["range"],
                "xaxis.autorange": False, "yaxis.autorange": False,
            })
            return
        self.ctx.state.preview_camera = deepcopy(DEFAULT_CAMERA)
        self.update()
        self.chart.run_plot_method("relayout", {"scene.camera": self.ctx.state.preview_camera})

    def front(self):
        self.ctx.state.preview_camera = deepcopy(XY_CAMERA)
        self.update()
        self.chart.run_plot_method("relayout", {"scene.camera": self.ctx.state.preview_camera})

    def export(self):
        self.chart.run_plot_method("downloadImage", {
            "format": "png", "filename": f"scene-{self.ctx.state.preview_mode}", "scale": 2})


def view_mode_control(ctx, update):
    def changed(event):
        ctx.state.preview_mode = event.value
        update()
    ui.select({"3d": "3D", "2d": "2D"}, value=ctx.state.preview_mode, on_change=changed).props(
        'outlined dense hide-bottom-space options-dense aria-label="Projection mode"').classes(
            "scene-mode-field").bind_value_from(ctx.state, "preview_mode")


def front_control(ctx, view):
    from .components import icon_button
    icon_button("crop_square", "XY front view", lambda: view().front()).bind_visibility_from(
        ctx.state, "preview_mode", lambda mode: mode == "3d")


def display_range_control(ctx, update):
    axis = infinite_axis(ctx.state.scene)
    if axis is None:
        return
    def changed(event):
        value = event.value
        if value is not None and 0 < value <= 1_000_000:
            ctx.state.preview_span_mm = float(value)
            update()
    axis_name = "XYZ"[axis]
    field = ui.number(value=ctx.state.preview_span_mm,
              min=1, max=1_000_000, step=50, on_change=changed).props(
                  f'outlined dense hide-bottom-space aria-label="{axis_name} / mm"').classes("wb-field scene-range-field")
    with field.add_slot("prepend"):
        ui.html(f'<span class="axis-tag axis-tag-{axis_name.lower()}">{axis_name}</span>', sanitize=False)
    with field.add_slot("append"):
        ui.label("mm").classes("range-unit-suffix mono")
    with field:
        ui.tooltip(f"Extruded 3D display span along invariant {axis_name}-axis (mm)")
    # The display window only affects extrusion of an infinite axis in 3D.
    field.bind_visibility_from(ctx.state, "preview_mode", lambda mode: mode == "3d")
