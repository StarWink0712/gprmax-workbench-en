"""Batch design embedded in the model inspector, using actual schema fields."""
from nicegui import ui

from .. import components as c
from ..batch_parameters import scan_parameters
from ..terms import format_issue_message
from ...units import UNITS


def render(ctx):
    state = ctx.state
    report = state.report()
    available = scan_parameters(report.normalized_scene) if report.normalized_scene else {}
    if not available:
        ui.label("Base model configuration is invalid.").classes("panel-body muted")
        return
    if not state.batch_rows:
        path = state.batch_parameter if state.batch_parameter in available else next(iter(available))
        state.batch_rows.append({"path": path, "unit": available[path]["unit"], "values": state.batch_values})

    def invalidate():
        state.batch_candidates.clear()
        candidates.refresh()

    @ui.refreshable
    def rows():
        for index, row in enumerate(state.batch_rows):
            with ui.element("div").classes("scan-row"):
                widgets = {}
                def select(event, r=row, w=widgets):
                    r["path"] = event.value
                    r["unit"] = available[event.value]["unit"]
                    units = UNITS[available[event.value]["dimension"]]
                    w["unit"].set_options({unit: unit or "Dimensionless" for unit in units}, value=r["unit"])
                    w["unit"].props("hide-dropdown-icon" if available[event.value]["dimension"] == "dimensionless"
                                    else "hide-dropdown-icon=false")
                    invalidate()
                c.select(f"Sweep Parameter {index + 1}", {key: value["label"] for key, value in available.items()},
                         row["path"], select).classes("scan-choice")
                choice = available.get(row["path"])
                unit_options = list(UNITS[choice["dimension"]]) if choice else [row["unit"]]
                unit_field = c.select(f"Unit {index + 1}", {unit: unit or "Dimensionless" for unit in unit_options}, row["unit"],
                                      lambda e, r=row: (r.update(unit=e.value), invalidate())).classes("scan-unit")
                if len(unit_options) == 2 and choice and choice["dimension"] == "dimensionless":
                    unit_field.props("hide-dropdown-icon")
                widgets["unit"] = unit_field
                widgets["values"] = c.text_input(f"Candidate Values {index + 1}", row["values"],
                                                lambda e, r=row: (r.update(values=e.value), invalidate()),
                                                "e.g. 600, 800, 1000").classes("scan-values")
                c.icon_button("close", f"Remove sweep parameter {index + 1}",
                              lambda i=index: (state.batch_rows.pop(i), invalidate(), rows.refresh())).set_visibility(
                                  len(state.batch_rows) > 1)

    @ui.refreshable
    def candidates():
        if not state.batch_candidates:
            ui.label("No sweep candidates generated yet.").classes("batch-empty")
        else:
            with ui.element("div").classes("candidate-list"):
                for candidate in state.batch_candidates:
                    with ui.element("div").classes("candidate-row"):
                        ui.label(f"{candidate['ordinal']:02d}").classes("candidate-index")
                        with ui.column().classes("gap-0"):
                            ui.label(" · ".join(
                                f"{v['label']}={v['value']:g} {v['unit']}".strip() for v in candidate["variations"]
                            )).classes("record-name")
                            errors = [format_issue_message(i) for i in candidate["issues"] if i.severity == "error"]
                            if errors:
                                ui.label("; ".join(errors[:2])).classes("small muted")
                        c.badge("Valid" if candidate["valid"] else "Invalid", "success" if candidate["valid"] else "warning")
            with ui.row().classes("batch-actions"):
                count = len(state.batch_candidates)
                ui.label(f"{count} candidate{'s' if count != 1 else ''}").classes("small")
                ui.space()
                c.button("Save Sweep Collection", save, "playlist_add", "primary")

    def expand():
        result = c.safe_action(lambda: ctx.services.expand_batch(state))
        if result:
            candidates.refresh()

    def save():
        result = c.safe_action(lambda: ctx.services.save_batch(state), "Sweep collection saved")
        if result:
            ctx.navigate("history")

    def add():
        selected = {row["path"] for row in state.batch_rows}
        path = next((path for path in available if path not in selected), None)
        if path:
            state.batch_rows.append({"path": path, "unit": available[path]["unit"], "values": ""})
            invalidate()
            rows.refresh()

    with ui.element("div").classes("batch-editor"):
        with ui.element("div").classes("batch-meta"):
            c.text_input("Sweep Collection Name", state.batch_name,
                         lambda e: (setattr(state, "batch_name", e.value), invalidate()))
            c.select("Combination Mode", {"product": "Cartesian Product (All)", "paired": "Paired (Zip)"}, state.batch_mode,
                     lambda e: (setattr(state, "batch_mode", e.value), invalidate()))
        rows()
        with ui.row().classes("batch-actions"):
            c.button("Add Parameter", add, "add", "ghost")
            ui.space()
            c.button("Preview Sweep", expand, "fact_check", "primary")
        candidates()
