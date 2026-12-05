"""Small reusable UI elements with consistent semantics and styling."""

from nicegui import ui

from ..units import UNIT_PRESETS, split_quantity
from .terms import translate_ui_error


def button(text, callback=None, icon=None, kind="secondary"):
    return ui.button(text, on_click=callback, icon=icon, color=None).props("no-caps unelevated").classes(f"wb-button {kind}")


def icon_button(icon, label, callback):
    element = ui.button(icon=icon, on_click=callback, color=None).props("flat round dense").classes("icon-button")
    element.props["aria-label"] = label
    with element:
        ui.tooltip(label)
    return element


def badge(text, kind="neutral"):
    return ui.label(text).classes(f"status-badge {kind}")


def page_heading(title, description="", eyebrow=None):
    with ui.element("div").classes("page-heading"):
        if eyebrow:
            ui.label(eyebrow).classes("page-eyebrow mono")
        ui.label(title).classes("page-title")
        if description:
            ui.label(description).classes("page-description")


def panel_heading(title, subtitle=None, icon=None):
    with ui.row().classes("panel-heading"):
        if icon:
            ui.icon(icon).classes("muted-icon")
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(title).classes("panel-title")
            if subtitle:
                ui.label(subtitle).classes("small muted")


def empty_state(icon, title, description, action=None):
    with ui.column().classes("empty-state"):
        ui.icon(icon).classes("empty-icon")
        ui.label(title).classes("empty-title")
        if description:
            ui.label(description).classes("muted empty-description")
        if action:
            button(action[0], action[1], kind="primary")


def text_input(label, value="", callback=None, placeholder=None):
    return ui.input(label, value=str(value) if value is not None else "",
                    on_change=callback, placeholder=placeholder).props("outlined dense hide-bottom-space").classes("wb-field")


def axis_input(axis, value="", callback=None, placeholder=None):
    element = ui.input(value=str(value) if value is not None else "",
                       on_change=callback, placeholder=placeholder).props(
        f'outlined dense hide-bottom-space aria-label="{axis}"'
    ).classes(f"wb-field axis-field axis-{axis.lower()}")
    with element.add_slot("prepend"):
        ui.html(f'<span class="axis-tag axis-tag-{axis.lower()}">{axis}</span>', sanitize=False)
    return element


def quantity_input(label, value, dimension, callback, *, optional=False, allow_inf=False, placeholder=None):
    presets = list(UNIT_PRESETS.get(dimension, ()))
    if allow_inf and "inf" not in presets:
        presets.append("inf")
    num_text, unit_val = split_quantity(value, dimension)
    if unit_val not in presets and presets:
        unit_val = presets[0]

    state = {"num": num_text, "unit": unit_val, "syncing": False}

    def emit_combined():
        if state["unit"] == "inf":
            callback("inf")
            return
        raw_num = (state["num"] or "").strip()
        if not raw_num:
            callback(None if optional else "")
            return
        if raw_num.lower() in {"inf", "-inf"}:
            callback(raw_num.lower())
            return
        callback(f"{raw_num} {state['unit']}".strip())

    with ui.element("div").classes("wb-quantity-group") as group:
        inp = ui.input(label, value="" if state["unit"] == "inf" else state["num"],
                       placeholder="Infinite (inf)" if state["unit"] == "inf" else placeholder).props(
            "outlined dense hide-bottom-space"
        ).classes("wb-field wb-quantity-number")
        if state["unit"] == "inf":
            inp.disable()
        sel = ui.select({u: u for u in presets}, value=state["unit"]).props(
            f'outlined dense options-dense hide-bottom-space popup-content-class=wb-select-menu aria-label="{label} unit"'
        ).classes("wb-field wb-quantity-unit")

        def on_num(event):
            if state["syncing"]:
                return
            state["num"] = event.value
            emit_combined()

        def on_unit(event):
            if state["syncing"]:
                return
            prev = state["unit"]
            state["unit"] = event.value
            state["syncing"] = True
            try:
                if state["unit"] == "inf":
                    inp.set_value("")
                    inp.props('placeholder="Infinite (inf)"')
                    inp.disable()
                else:
                    inp.enable()
                    inp.props(f'placeholder="{placeholder or ""}"')
                    if prev == "inf" and not state["num"]:
                        state["num"] = "0"
                        inp.set_value("0")
            finally:
                state["syncing"] = False
            emit_combined()

        inp.on_value_change(on_num)
        sel.on_value_change(on_unit)
    return group


def select(label, options, value=None, callback=None, multiple=False):
    # Keep broken references visible and editable instead of crashing the page.
    options = dict(options) if isinstance(options, dict) else {option: str(option) for option in options}
    values = value if multiple and isinstance(value, list) else [value]
    for selected in values:
        if selected is not None and selected not in options:
            options[selected] = f"{selected} (missing reference)"
    return ui.select(options, label=label, value=value, on_change=callback, multiple=multiple).props(
        "outlined dense options-dense hide-bottom-space popup-content-class=wb-select-menu"
    ).classes("wb-field")


def safe_action(action, success=None):
    try:
        result = action()
        if success:
            ui.notify(success, type="positive", position="top")
        return result
    except (ValueError, KeyError, OSError) as exc:
        ui.notify(translate_ui_error(str(exc)), type="negative", position="top", timeout=6000)
        return None


def name_dialog(title, initial, on_save):
    with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
        ui.label(title).classes("dialog-title")
        name = text_input("Display Name", initial)
        with ui.row().classes("dialog-actions"):
            button("Cancel", dialog.close)
            def save():
                result = safe_action(lambda: on_save(name.value))
                if result is not None:
                    dialog.close()
            button("Save Name", save, kind="primary")
    dialog.open()
    return dialog
