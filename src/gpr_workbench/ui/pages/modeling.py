import json

from nicegui import ui

from ...compiler import compile_scene
from ...registry import api_entry, catalogue
from ...units import UNIT_PRESETS, UNITS, format_quantity, split_quantity, to_si
from ...validation import check_scene
from .. import components as c
from ..scene_preview import ScenePreview, display_range_control, front_control, view_mode_control
from ..layout import resize_handle
from . import batch
from ..agent_cards import diff_rows
from ..terms import format_issue_message, translate_compiler_error


SECTIONS = [
    ("domain", "Domain & Grid", "grid_view"),
    ("materials", "Materials", "layers"),
    ("geometry", "Geometry", "category"),
    ("waveforms", "Waveforms", "graphic_eq"),
    ("sources", "Sources (Tx)", "sensors"),
    ("receivers", "Receivers (Rx)", "radio_button_checked"),
    ("acquisition", "Acquisition", "linear_scale"),
    ("outputs", "Outputs", "output"),
    ("execution", "Solver", "memory"),
    ("advanced_objects", "Advanced API", "tune"),
]

MATERIAL_PALETTE = ("#5ba890", "#c99a5b", "#6f8fb8", "#a882a6")


def render(ctx):
    with ui.element("div").classes("modeling-page"):
        if ctx.state.draft_order:
            active_tab = ctx.active_tab_controls or (None, None)
            render_workspace(ctx, *active_tab)
        else:
            with ui.row().classes("model-empty"):
                c.button("Open Model", ctx.open_model_dialog, "folder_open")
                c.button("New Model", ctx.new_model_dialog, "add", "primary")


def _section_meta(scene, section):
    if section == "domain":
        sizes = scene.get("domain", {}).get("size", [])
        mode = scene.get("domain", {}).get("mode") or ("2D" if "inf" in sizes else "3D")
        tw = format_quantity(scene.get("time_window", {}).get("time"), "time")
        return f"{mode} · {tw}".strip(" ·")
    if section == "acquisition":
        traces = scene.get("acquisition", {}).get("traces", 1)
        return f"{traces} trace{'s' if traces != 1 else ''}"
    if section == "outputs":
        tags = []
        if scene.get("outputs", {}).get("geometry_view"):
            tags.append("geometry")
        if scene.get("acquisition", {}).get("merge_bscan"):
            tags.append("bscan.out")
        return " · ".join(tags) if tags else "Default .h5"
    if section == "execution":
        backend = (scene.get("execution", {}).get("backend") or "cpu").upper()
        precision = "FP32" if scene.get("execution", {}).get("precision", "single") == "single" else "FP64"
        return f"{backend} · {precision}"
    if section == "advanced_objects":
        count = len(scene.get("advanced_objects", []))
        return f"{count} item{'s' if count != 1 else ''}" if count else ""
    return ""


def _item_visual(scene, section, index, obj):
    materials = scene.get("materials", [])
    mat_colors = {m.get("id"): MATERIAL_PALETTE[i % len(MATERIAL_PALETTE)] for i, m in enumerate(materials)}
    if section == "materials":
        er = obj.get("er")
        return mat_colors.get(obj.get("id"), MATERIAL_PALETTE[index % len(MATERIAL_PALETTE)]), (f"εr={er:g}" if isinstance(er, (int, float)) else f"εr={er}")
    if section == "geometry":
        mat_id = obj.get("material_id")
        swatch = "#94a3b8" if mat_id == "free_space" else mat_colors.get(mat_id, "#c86d3b")
        if obj.get("kind") != "box" and obj.get("radius") is not None:
            meta = f"r={format_quantity(obj['radius'], 'length')}"
        else:
            meta = "PEC" if mat_id == "pec" else str(mat_id or "")
        return swatch, meta
    if section == "waveforms":
        freq = obj.get("freq")
        return None, format_quantity(freq, "frequency") if freq is not None else str(obj.get("wave_type") or "")
    if section == "sources":
        return "var(--tx-color)", f"Pol {str(obj.get('polarisation', '')).upper()}".strip()
    if section == "receivers":
        outputs = obj.get("outputs") or []
        return "var(--rx-color)", ",".join(outputs[:2])
    return None, ""


def render_workspace(ctx, active_button, active_close):
    state = ctx.state
    previews = {}

    def selected_geometry():
        section, index = state.selection
        if section == "geometry" and index is not None and index < len(state.scene.get("geometry", [])):
            return state.scene["geometry"][index]["id"]
        return None

    def update_previews():
        for view in previews.values():
            view.selected = selected_geometry()
            view.update()

    def switch_inspector(tab):
        if state.modeling_tab == tab:
            return
        state.modeling_tab = tab
        ctx.chat.view = None
        inspector.refresh()

    def select_object(selection):
        moved = state.selection != selection
        if moved:
            state.selection = selection
            object_tree.refresh()
            update_previews()
        if state.modeling_tab != "parameters":
            switch_inspector("parameters")
        elif moved:
            inspector.refresh()

    def select_geometry(identifier):
        for index, obj in enumerate(state.scene.get("geometry", [])):
            if obj.get("id") == identifier:
                select_object(("geometry", index))
                break

    def run_check():
        state.dock_open = True
        state.observation_tab = "checks"
        observations.refresh()
        c.safe_action(
            lambda: "ok" if state.report().valid else (_ for _ in ()).throw(ValueError("Validation errors found; inspect the Validation panel on the left.")),
            "Static validation passed",
        )

    with ui.element("div").classes("page-toolbar model-toolbar"):
        with ui.row().classes("model-identity items-center"):
            ui.icon("architecture").classes("model-file-icon")
            def rename(event):
                state.set_value("display_name", event.value)
                title = event.value or "Untitled Model"
                if active_button is not None:
                    active_button.set_text(title)
                if active_close is not None:
                    active_close.props["aria-label"] = f"Close model {title}"
            ui.input(value=state.scene["display_name"], on_change=rename, placeholder="Untitled Model").props(
                'dense borderless hide-bottom-space aria-label="Model name"'
            ).classes("model-inline-name")
        with ui.element("div").classes("toolbar-actions"):
            c.icon_button("undo", "Undo parameter change", lambda: (state.undo(), ctx.refresh()))
            c.button("Validate", run_check, "fact_check", "ghost")
            c.button("Save Draft", lambda: c.safe_action(lambda: ctx.services.save_model(state), "Model saved"), "save")
            c.button("Stage Experiment", ctx.experiment_dialog, "playlist_add", "primary")

    def changed(path, value):
        state.set_value(path, value)
        update_previews()
        object_tree.refresh()
        observations.refresh()
        diagnostics.refresh()
        input_preview.refresh()

    def enlarge_preview():
        with ui.dialog() as dialog, ui.card().classes("wb-dialog scene-dialog"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Scene Viewport").classes("panel-title")
                with ui.row().classes("items-center gap-1"):
                    front_control(ctx, lambda: previews["large"])
                    c.icon_button("home", "Reset view", lambda: previews["large"].reset())
                    c.icon_button("close", "Close expanded viewport", dialog.close)
            with ui.row().classes("scene-controls"):
                view_mode_control(ctx, update_previews)
                ui.space()
                display_range_control(ctx, update_previews)
            previews["large"] = ScenePreview(ctx, selected=selected_geometry(), on_select=select_geometry)
        def closed():
            previews.pop("large", None)
            update_previews()
        dialog.on("hide", closed)
        dialog.open()

    @ui.refreshable
    def diagnostics():
        report = state.report()
        err_count = sum(issue.severity == "error" for issue in report.issues)
        with ui.element("div").classes("diagnostic-summary"):
            ui.icon("check_circle" if report.valid else "error_outline").style(
                f"color: {'var(--positive)' if report.valid else 'var(--negative)'};font-size:16px"
            )
            ui.label("Validation passed" if report.valid else "Issues detected").classes("panel-title")
            c.badge(f"{err_count} error{'s' if err_count != 1 else ''}",
                    "success" if report.valid else "warning")
        issues = [issue for issue in report.issues if issue.severity in {"error", "warning"}]
        if issues:
            with ui.element("div").classes("diagnostic-rows"):
                for issue in issues[:12]:
                    with ui.element("div").classes("diagnostic-row"):
                        c.badge({"error": "Error", "warning": "Warn"}[issue.severity], "warning")
                        with ui.column().classes("gap-0"):
                            ui.label(format_issue_message(issue))
                            if issue.path:
                                ui.label(issue.path).classes("issue-path")

    @ui.refreshable
    def input_preview():
        try:
            text = compile_scene(state.scene)
        except ValueError as exc:
            ui.label(translate_compiler_error(str(exc))).classes("input-error small")
        else:
            ui.code(text, language="text").classes("left-input-preview")

    def export_input():
        text = compile_scene(state.scene)
        ui.download(text.encode("utf-8"), "model.in", "text/plain")
        return text

    @ui.refreshable
    def observations():
        def open_tab(tab):
            state.observation_tab = tab
            state.dock_open = True
            observations.refresh()

        report = state.report()
        err_count = sum(issue.severity == "error" for issue in report.issues)
        with ui.element("div").classes("panel diagnostics left-diagnostics" + ("" if state.dock_open else " collapsed")):
            with ui.element("div").classes("dock-toolbar"):
                for tab, label in (("checks", "Validation"), ("input", "Input (.in)")):
                    active = state.dock_open and state.observation_tab == tab
                    c.button(label, lambda target=tab: open_tab(target), kind="ghost").classes(
                        "workbench-tab" + (" active" if active else "")).props(f'aria-pressed="{str(active).lower()}"')
                ui.space()
                ui.element("span").classes("dock-status-dot " + ("ok" if report.valid else "err")).props(
                    f'title="{"Static checks passed" if report.valid else f"{err_count} error(s) require attention"}"'
                )
                c.icon_button("expand_more" if state.dock_open else "expand_less",
                              "Collapse diagnostics dock" if state.dock_open else "Expand diagnostics dock",
                              lambda: (setattr(state, "dock_open", not state.dock_open), observations.refresh()))
            if state.dock_open:
                with ui.element("div").classes("dock-body w-full"):
                    if state.observation_tab == "checks":
                        diagnostics()
                    else:
                        with ui.element("div").classes("left-input-actions"):
                            c.button("Download .in", lambda: c.safe_action(export_input), "download", "ghost")
                            c.button("JSON", lambda: ui.download(
                                json.dumps(state.scene, ensure_ascii=False, indent=2).encode(), "scene.json", "application/json"
                            ), "data_object", "ghost")
                        input_preview()

    @ui.refreshable
    def object_tree():
        for section, title, icon in SECTIONS:
            with ui.element("div").classes("tree-group"):
                if isinstance(state.scene.get(section), list) and section != "advanced_objects":
                    with ui.element("div").classes("tree-caption"):
                        ui.label(title)
                        c.icon_button("add", f"Add to {title}", lambda s=section: add_object(ctx, s))
                    for index, obj in enumerate(state.scene[section]):
                        default_item_name = (
                            f"Source Tx {index+1}" if section == "sources"
                            else f"Receiver Rx {index+1}" if section == "receivers"
                            else f"{title} {index+1}"
                        )
                        label = obj.get("display_name") or obj.get("id") or default_item_name
                        glyph = {"box": "layers", "cylinder": "view_in_ar", "sphere": "circle"}.get(obj.get("kind"), icon)
                        swatch, meta = _item_visual(state.scene, section, index, obj)
                        tree_button(ctx, label, glyph, (section, index), select_object,
                                    child=True, swatch=swatch, meta=meta)
                else:
                    tree_button(ctx, title, icon, (section, None), select_object,
                                meta=_section_meta(state.scene, section))

    @ui.refreshable
    def inspector():
        with ui.element("div").classes("inspector-tabs model-inspector-tabs"):
            for tab, label in (("parameters", "Properties"), ("batch", "Parameter Sweep"), ("agent", "Agent")):
                active = state.modeling_tab == tab
                c.button(label, lambda target=tab: switch_inspector(target), kind="ghost").classes(
                    "workbench-tab" + (" active" if active else "")).props(f'aria-pressed="{str(active).lower()}"')
        if state.modeling_tab == "agent":
            with ui.element("div").classes("model-chat"):
                ctx.agent_panel()
        elif state.modeling_tab == "batch":
            with ui.element("div").classes("inspector-body"):
                batch.render(ctx)
        else:
            section, index = state.selection
            selected = state.scene.get(section)
            obj = selected[index] if index is not None else selected
            section_title = next(title for key, title, _ in SECTIONS if key == section)
            fallback_title = (
                f"Source Tx {index + 1}" if section == "sources" and index is not None
                else f"Receiver Rx {index + 1}" if section == "receivers" and index is not None
                else section_title
            )
            title = (obj.get("display_name") or obj.get("id") or fallback_title) if isinstance(obj, dict) and index is not None else section_title
            with ui.element("div").classes("inspector-body"):
                with ui.element("div").classes("parameter-header"):
                    with ui.column().classes("inspector-selection"):
                        if index is not None:
                            ui.label(section_title).classes("inspector-category")
                        ui.label(title or section_title).classes("panel-title inspector-object-name")
                    if index is not None:
                        c.icon_button("delete_outline", "Delete selected object (undoable)",
                                      lambda: (state.remove_selected(), ctx.refresh(), ui.notify("Object deleted")))
                render_fields(ctx, changed)

    with ui.element("div").classes("model-layout studio-layout").style(
        f'--object-width:{state.layout["object-width"]}px;--agent-width:{state.layout["agent-width"]}px'
    ):
        with ui.element("aside").classes("model-left").props('aria-label="Scene hierarchy"'):
            c.panel_heading("Scene Tree", icon="account_tree")
            with ui.element("div").classes("object-tree"):
                object_tree()
            observations()
        resize_handle(ctx, "object-width", state.layout["object-width"], 190, 360, "Resize scene tree pane")

        with ui.element("section").classes("scene-panel studio-viewport").props('aria-label="Scene viewport"'):
            with ui.element("div").classes("preview-toolbar"):
                with ui.row().classes("viewport-title items-center"):
                    ui.icon("view_in_ar").classes("muted-icon")
                    ui.label("Viewport").classes("panel-title")
                with ui.row().classes("viewport-actions items-center"):
                    view_mode_control(ctx, update_previews)
                    display_range_control(ctx, update_previews)
                    front_control(ctx, lambda: previews["main"])
                    c.icon_button("home", "Reset view", lambda: previews["main"].reset())
                    c.icon_button("open_in_full", "Expand viewport", enlarge_preview)
                    c.icon_button("download", "Export PNG", lambda: previews["main"].export())
            previews["main"] = ScenePreview(ctx, selected=selected_geometry(), on_select=select_geometry)
            with ui.element("div").classes("preview-footer viewport-footer"):
                for label, marker in (("Host Medium", "material"), ("Target", "target"), ("Selected", "selected"), ("Tx", "tx"), ("Rx", "rx")):
                    with ui.row().classes("viewport-key items-center"):
                        ui.element("span").classes(f"viewport-mark {marker}")
                        ui.label(label)
                ui.label("mm").classes("viewport-units mono")
        resize_handle(ctx, "agent-width", state.layout["agent-width"], 280, 520, "Resize inspector pane", direction=-1)
        with ui.element("aside").classes("studio-inspector").props('aria-label="Inspector and tools"'):
            inspector()


def tree_button(ctx, title, icon, selection, on_select, *, child=False, swatch=None, meta=""):
    active = ctx.state.selection == selection
    classes = "tree-item" + (" tree-child" if child else "") + (" selected" if active else "")
    btn = ui.button(on_click=lambda: on_select(selection), color=None).props(
        f'flat no-caps aria-label="{title}" aria-pressed="{str(active).lower()}"'
    ).classes(classes)
    with btn:
        with ui.element("span").classes("tree-item-main"):
            if swatch:
                ui.element("span").classes("tree-swatch").style(f"background:{swatch}")
            else:
                ui.icon(icon).classes("tree-icon")
            ui.label(title).classes("tree-label")
        if meta:
            ui.label(meta).classes("tree-meta mono")


def add_object(ctx, section):
    if section != "geometry":
        ctx.state.add_object(section)
        ctx.refresh()
        return
    with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
        ui.label("Add Geometry Object").classes("dialog-title")
        kind = c.select("Primitive Type", {"box": "Box / Layer (#box)", "sphere": "Sphere (#sphere)", "cylinder": "Cylinder / Pipe (#cylinder)"}, "cylinder")
        with ui.row().classes("dialog-actions"):
            c.button("Cancel", dialog.close)
            c.button("Add Object", lambda: (ctx.state.add_object("geometry", kind.value),
                                         setattr(ctx.state, "modeling_tab", "parameters"), dialog.close(), ctx.refresh()),
                     kind="primary")
    dialog.open()


def render_fields(ctx, changed):
    state = ctx.state
    section, index = state.selection
    prefix = f"{section}.{index}" if index is not None else section
    obj = state.scene.setdefault("outputs", {}) if section == "outputs" else state.scene.get(section, {})
    if index is not None:
        obj = obj[index]
    scope = (
        {"domain", "grid", "time_window", "pml_cells"} if section == "domain"
        else {"outputs", "acquisition", "execution", "result_intent"} if section == "outputs"
        else {section}
    )
    changes = [row for row in state.agent_changes if row["path"].split(".")[0] in scope
               and (index is None or row["path"] == section or row["path"].startswith(prefix + "."))]
    if changes:
        with ui.expansion(f"Agent Changes · {len(changes)}", icon="difference", value=True).classes(
                "agent-proposal-card span-full"):
            diff_rows(changes)

    def field(label, key, value=None, placeholder=None, optional=False, dimension=None, allow_inf=False):
        actual = obj.get(key) if value is None and isinstance(obj, dict) else value
        path = f"{prefix}.{key}"
        if dimension and dimension != "dimensionless":
            element = c.quantity_input(
                label, actual, dimension,
                lambda val: changed(path, val),
                optional=optional, allow_inf=allow_inf, placeholder=placeholder,
            ).classes("span-full")
        else:
            shown = format_quantity(actual, dimension) if dimension else actual
            element = c.text_input(label, shown,
                                   lambda e: changed(path, None if optional and not e.value else e.value),
                                   placeholder)
        if any(row["path"] == path or path.startswith(row["path"] + ".") for row in state.agent_changes):
            element.classes("agent-changed-field")
        return element

    def _axis_number_in_unit(val, unit_name):
        if val is None:
            return ""
        if isinstance(val, str) and val.strip().lower() in {"inf", "-inf"}:
            return val.strip().lower()
        try:
            si_val = to_si(val, "length", ("inf", "-inf"))
        except ValueError:
            return str(val)
        if isinstance(si_val, str):
            return si_val
        scaled = float(si_val) / UNITS["length"][unit_name]
        return f"{round(scaled, 6):g}"

    def point_fields(title, key, values, hint=None, *, base_prefix=None, allow_inf=True):
        target_prefix = base_prefix if base_prefix is not None else f"{prefix}.{key}"
        presets = list(UNIT_PRESETS["length"])
        detected_unit = "mm"
        for item in values:
            if item not in (None, 0, "0", "inf", "-inf"):
                _, u = split_quantity(item, "length", "mm")
                if u in presets:
                    detected_unit = u
                    break
        group_state = {"unit": detected_unit, "inputs": [], "syncing": False}

        with ui.row().classes("field-section-row span-full"):
            with ui.label(title).classes("field-section"):
                if hint:
                    ui.tooltip(hint)
            unit_sel = ui.select({u: u for u in presets}, value=detected_unit).props(
                f'outlined dense options-dense hide-bottom-space popup-content-class=wb-select-menu aria-label="{title} unit"'
            ).classes("wb-field point-unit-select")

        with ui.element("div").classes("coordinate-fields span-full"):
            for axis, value in enumerate(values):
                axis_name = "XYZ"[axis]
                shown_num = _axis_number_in_unit(value, detected_unit)

                def on_axis_change(e, a=axis):
                    if group_state["syncing"]:
                        return
                    raw_txt = (e.value or "").strip()
                    if allow_inf and raw_txt.lower() in {"inf", "-inf"}:
                        changed(f"{target_prefix}.{a}", raw_txt.lower())
                    elif raw_txt == "":
                        changed(f"{target_prefix}.{a}", "")
                    else:
                        changed(f"{target_prefix}.{a}", f"{raw_txt} {group_state['unit']}")

                element = c.axis_input(axis_name, shown_num, on_axis_change,
                                       "Value / inf" if allow_inf else "Value")
                group_state["inputs"].append(element)
                path = f"{target_prefix}.{axis}"
                if any(row["path"] == path or path.startswith(row["path"] + ".") for row in state.agent_changes):
                    element.classes("agent-changed-field")

        def on_group_unit_change(event):
            new_unit = event.value
            group_state["unit"] = new_unit
            for axis, inp in enumerate(group_state["inputs"]):
                txt = (inp.value or "").strip()
                if txt and txt.lower() not in {"inf", "-inf"}:
                    changed(f"{target_prefix}.{axis}", f"{txt} {new_unit}")

        unit_sel.on_value_change(on_group_unit_change)

    if section == "advanced_objects":
        render_advanced(ctx)
        return
    with ui.element("div").classes("parameter-grid"):
        if section == "domain":
            c.select("Domain Mode (#domain_mode)", {None: "Auto-detect", "3D": "3D", "TM": "2D TM", "TE": "2D TE"},
                     obj.get("mode"), lambda e: changed("domain.mode", e.value)).classes("span-full")
            point_fields("Domain Size (#domain)", "size", obj["size"])
            point_fields("Grid Spacing (#dx_dy_dz)", "spacing", state.scene["grid"]["spacing"],
                         base_prefix="grid.spacing", allow_inf=False)
            c.quantity_input("Time Window (#time_window)", state.scene["time_window"].get("time"), "time",
                             lambda val: changed("time_window.time", val),
                             optional=True, placeholder="e.g. 12").classes("span-full")
            ui.number("Iterations (opt.)", value=state.scene["time_window"].get("iterations"),
                      on_change=lambda e: changed("time_window.iterations", int(e.value) if e.value is not None else None),
                      min=1).props("outlined dense hide-bottom-space").classes("wb-field").tooltip(
                          "Ignored when physical time window is set; gprMax computes iterations from dt.")
            c.text_input("CFL Factor", format_quantity(state.scene["grid"].get("time_step_factor", 1), "dimensionless"),
                         lambda e: changed("grid.time_step_factor", e.value)).tooltip(
                             "Time-step stability factor (#time_step_stability_factor, 0 < f <= 1)")
            if state.scene.get("pml_cells") is not None:
                ui.label("PML Thickness (#pml_cells)").classes("field-section span-full")
                for face, value in enumerate(state.scene["pml_cells"]):
                    ui.number(["x0 (X min)", "y0 (Y min)", "z0 (Z min)", "xmax (X max)", "ymax (Y max)", "zmax (Z max)"][face], value=value, min=0,
                              on_change=lambda e, f=face: changed(f"pml_cells.{f}", int(e.value or 0))).props("outlined dense hide-bottom-space").classes("wb-field")
        elif section == "geometry":
            field("Object Name", "display_name").classes("span-full")
            c.select("Material", ["pec", "free_space"] + [m["id"] for m in state.scene["materials"]],
                     obj.get("material_id"), lambda e: changed(prefix + ".material_id", e.value)).classes("span-full")
            if obj["kind"] != "box":
                field("Radius", "radius", placeholder="e.g. 30", dimension="length")
            if obj["kind"] == "sphere":
                point_fields("Sphere Center", "center", obj["center"])
            elif obj["kind"] == "cylinder":
                point_fields("Face 1 Center (p1)", "p1", obj["p1"],
                             "Coordinates of the first circular end-face center; the vector from p1 to p2 defines cylinder axis and length.")
                point_fields("Face 2 Center (p2)", "p2", obj["p2"],
                             "Coordinates of the opposite circular end-face center.")
            else:
                point_fields("Lower Coordinates (p1)", "p1", obj["p1"])
                point_fields("Upper Coordinates (p2)", "p2", obj["p2"])
            with ui.expansion("Advanced Properties", icon="tune").props("dense").classes("model-advanced span-full"):
                with ui.element("div").classes("model-advanced-fields"):
                    field("Object ID", "id")
                    c.select("Smoothing", {None: "Default", "y": "On (y)", "n": "Off (n)"}, obj.get("averaging"),
                             lambda e: changed(prefix + ".averaging", e.value)).tooltip(
                                 "Dielectric smoothing across Yee cell boundaries (y/n)")
        elif section == "materials":
            field("Material Name", "display_name").classes("span-full")
            field("Material ID", "id").classes("span-full")
            field("Permittivity (εr)", "er", dimension="dimensionless").tooltip("Relative permittivity (f1 >= 1)")
            field("Permeability (μr)", "mr", dimension="dimensionless").tooltip("Relative permeability (f3 >= 1)")
            field("Conductivity (σ)", "se", placeholder="e.g. 10", dimension="conductivity", allow_inf=True)
            field("Magnetic Loss (σ*)", "sm", placeholder="0", dimension="magnetic_loss", allow_inf=True)
            field("Provenance & Assumptions", "provenance").classes("span-full")
        elif section == "waveforms":
            field("Waveform ID", "id")
            field("Amplitude", "amp", dimension="dimensionless")
            c.select("Waveform Type", ["ricker", "gaussian", "gauspulse", "gaussiandot", "gaussiandotnorm",
                                  "gaussiandotdot", "gaussiandotdotnorm", "gaussianprime", "gaussiandoubleprime",
                                  "sine", "contsine", "impulse"], obj["wave_type"],
                     lambda e: changed(prefix + ".wave_type", e.value)).classes("span-full")
            field("Center Frequency", "freq", placeholder="e.g. 800", dimension="frequency")
        elif section in ("sources", "receivers"):
            point_fields("Position", "position", obj["position"])
            if section == "sources":
                c.select("Source Type", {"hertzian_dipole": "Hertzian Dipole", "magnetic_dipole": "Magnetic Dipole"}, obj["kind"],
                         lambda e: changed(prefix + ".kind", e.value))
                c.select("Polarization", ["x", "y", "z"], obj["polarisation"],
                         lambda e: changed(prefix + ".polarisation", e.value))
                c.select("Waveform", [w["id"] for w in state.scene["waveforms"]], obj["waveform_id"],
                         lambda e: changed(prefix + ".waveform_id", e.value)).classes("span-full")
                field("Start Delay (optional)", "start", optional=True, dimension="time")
                field("Removal Time (optional)", "stop", optional=True, dimension="time")
            else:
                field("Receiver ID", "id", optional=True).classes("span-full")
                c.select("Output Components", ["Ex", "Ey", "Ez", "Hx", "Hy", "Hz", "Ix", "Iy", "Iz"],
                         obj.get("outputs"), lambda e: changed(prefix + ".outputs", e.value), multiple=True).classes("span-full")
        elif section == "acquisition":
            ui.number("Traces", value=obj.get("traces", 1), min=1,
                      on_change=lambda e: changed(prefix + ".traces", int(e.value or 1))).props("outlined dense hide-bottom-space").classes("wb-field")
            c.select("Result Intent", {"fields": "Field Data", "a_scan": "A-scan", "b_scan": "B-scan", "geometry": "Geometry"},
                     state.scene.get("result_intent", "fields"), lambda e: changed("result_intent", e.value))
            ui.switch("Merge B-scan (bscan.out)", value=obj.get("merge_bscan", False),
                      on_change=lambda e: changed(prefix + ".merge_bscan", e.value)).classes("span-full").tooltip("Stack per-trace outputs into bscan.out after multi-trace execution")
            point_fields("Tx Step per Trace (#src_steps)", "source_step", obj.get("source_step", [0, 0, 0]), allow_inf=False)
            point_fields("Rx Step per Trace (#rx_steps)", "receiver_step", obj.get("receiver_step", [0, 0, 0]), allow_inf=False)
        elif section == "outputs":
            ui.label("Geometry View (#geometry_view)").classes("field-section span-full")
            gv_enabled = bool(obj.get("geometry_view", False))
            ui.switch("Export Discretized Geometry (.vtkhdf)", value=gv_enabled,
                      on_change=lambda e: (changed("outputs.geometry_view", e.value), ctx.refresh())).classes("span-full").tooltip(
                          "Write ParaView-compatible .vtkhdf geometry files into the attempt artifact directory")
            c.select("Mesh Type", {"n": "Normal Voxel (n)", "f": "Fine Edge (f)"},
                     obj.get("geometry_view_type", "n"),
                     lambda e: changed("outputs.geometry_view_type", e.value))
            c.text_input("File Prefix", obj.get("geometry_view_filename", "geometry"),
                         lambda e: changed("outputs.geometry_view_filename", e.value or "geometry"),
                         "Default: geometry")
            ui.label("Simulation Output & Build Mode").classes("field-section span-full")
            c.select("Result Intent", {"fields": "Field Data", "a_scan": "A-scan", "b_scan": "B-scan", "geometry": "Geometry"},
                     state.scene.get("result_intent", "fields"), lambda e: changed("result_intent", e.value)).classes("span-full")
            ui.switch("Merge bscan.out after multi-trace run", value=state.scene.get("acquisition", {}).get("merge_bscan", False),
                      on_change=lambda e: changed("acquisition.merge_bscan", e.value)).classes("span-full")
            ui.switch("Geometry Only (skip FDTD time stepping)", value=state.scene.get("execution", {}).get("geometry_only", False),
                      on_change=lambda e: changed("execution.geometry_only", e.value)).classes("span-full")
        elif section == "execution":
            c.select("Backend", {"cpu": "CPU", "cuda": "NVIDIA CUDA", "opencl": "OpenCL", "metal": "Apple Metal"},
                     obj.get("backend", "cpu"), lambda e: changed(prefix + ".backend", e.value))
            c.select("Precision", {"single": "Single (FP32)", "double": "Double (FP64)"}, obj.get("precision", "single"),
                     lambda e: changed(prefix + ".precision", e.value))
            ui.number("OpenMP Threads", value=obj.get("omp_threads"), min=1,
                      on_change=lambda e: changed(prefix + ".omp_threads", int(e.value) if e.value is not None else None)).props("outlined dense").classes("wb-field")
            def choose_devices(event):
                try:
                    tokens = (event.value or "").replace("\uff0c", ",").split(",")
                    value = [int(token.strip()) for token in tokens if token.strip()] or None
                    if value is not None and (any(device < 0 for device in value) or len(set(value)) != len(value)):
                        raise ValueError
                    changed(prefix + ".device_ids", value)
                except ValueError:
                    ui.notify("Enter unique non-negative GPU device IDs separated by commas.", type="negative")
            with c.text_input("GPU Devices", ",".join(map(str, obj.get("device_ids") or [])), choose_devices,
                              "Auto; e.g. 0"):
                ui.tooltip("Device indices reported by gprMax; unused when backend is CPU")
            ui.label("Execution Flags").classes("field-section span-full")
            with ui.column().classes("span-full gap-1"):
                for key, label in [
                    ("geometry_only", "Geometry Only (skip FDTD time stepping)"),
                    ("study", "Official Study Mode"),
                    ("subgrid", "Huygens Subgridding (HSG, 3D CPU)"),
                ]:
                    ui.switch(label, value=obj.get(key, False),
                              on_change=lambda e, k=key: changed(prefix + "." + k, e.value)).props("dense").classes("small")
            c.button("Stage Experiment", ctx.experiment_dialog, "playlist_add", "primary").classes("span-full")


def render_advanced(ctx):
    entries = catalogue()["python_api"]
    choices = {entry["id"]: entry["title"] + " · " + entry["category"] for entry in entries if entry["role"] != "result"}
    with ui.column().classes("panel-body w-full gap-4"):
        c.badge("Schema registration only (not compiled to .in yet)", "warning")
        selector = ui.select(choices, label="Official gprMax API", value=next(iter(choices)),
                             with_input=True).props("outlined dense use-input").classes("wb-field")
        @ui.refreshable
        def detail():
            entry = api_entry(selector.value)
            ui.label(entry["id"]).classes("small mono muted")
            ui.label("Parameters: " + ", ".join(field["name"] for field in entry["parameters"])).classes("small muted")
            ui.link("Official Documentation", entry["source_url"], new_tab=True).classes("small")
        selector.on_value_change(lambda: detail.refresh())
        detail()
        editor = ui.textarea("Parameters (JSON)", value="{}").props("outlined").classes("wb-field")
        def register():
            parameters = json.loads(editor.value)
            if not isinstance(parameters, dict):
                raise ValueError("Parameters must be a JSON object")
            ctx.state.remember()
            ctx.state.scene.setdefault("advanced_objects", []).append({"api_id": selector.value, "parameters": parameters})
            ctx.state.version += 1
            ctx.state.dirty = True
            ctx.state.batch_candidates.clear()
            ctx.refresh()
            return True
        c.button("Add to Draft", lambda: c.safe_action(register, "Added to draft"), "add", "primary")
        def remove(index):
            ctx.state.remember()
            ctx.state.scene["advanced_objects"].pop(index)
            ctx.state.version += 1
            ctx.state.dirty = True
            ctx.state.batch_candidates.clear()
            ctx.refresh()
        for index, obj in enumerate(ctx.state.scene.get("advanced_objects", [])):
            with ui.row().classes("w-full items-center"):
                ui.label(obj["api_id"].split(".")[-1]).classes("small mono")
                ui.space()
                c.icon_button("close", "Remove advanced object", lambda i=index: remove(i))
        with ui.expansion("Full Scene JSON Editor", icon="data_object").classes("w-full small"):
            raw = ui.textarea("Scene JSON", value=json.dumps(ctx.state.scene, ensure_ascii=False, indent=2)).props(
                "outlined autogrow"
            ).classes("wb-field mono")
            def replace():
                scene = json.loads(raw.value)
                report = check_scene(scene)
                if report.normalized_scene is None:
                    raise ValueError("Invalid scene structure; check field syntax and types.")
                ctx.state.remember()
                ctx.state.scene = scene
                ctx.state.dirty = True
                ctx.state.version += 1
                ctx.state.selection = ("domain", None)
                ctx.state.batch_candidates.clear()
                ctx.refresh()
                return True
            c.button("Apply JSON", lambda: c.safe_action(replace, "Scene updated"), "check", "primary")
