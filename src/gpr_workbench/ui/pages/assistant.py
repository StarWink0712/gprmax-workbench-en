from nicegui import ui

from .. import components as c
from ..chat import ChatView
from ..layout import resize_handle
from ..scene_preview import ScenePreview, display_range_control, front_control, view_mode_control
from ..agent_cards import diff_rows
from ..terms import RECORD_KIND_LABELS


def render(ctx):
    width = ctx.state.layout["content-width"]
    is_open = ctx.state.assistant_workspace_open
    layout_cls = "assistant-page" if is_open else "assistant-page workspace-collapsed"

    def toggle_workspace():
        ctx.state.assistant_workspace_open = not ctx.state.assistant_workspace_open
        ctx.refresh()

    with ui.element("div").classes(layout_cls).style(f"--content-width:{width}%"):
        ChatView(ctx)
        if not is_open:
            with ui.element("aside").classes("panel assistant-collapsed-rail"):
                c.icon_button("first_page", "Expand workspace", toggle_workspace)
                ui.label("WORKSPACE").classes("rail-vertical-label")
            return
        resize_handle(ctx, "content-width", width, 40, 65, "Resize chat and workspace panes", direction=-1, percent=True)
        with ui.element("section").classes("panel assistant-content"):
            with ui.element("div").classes("content-toolbar"):
                ui.icon("science").classes("muted-icon")
                ui.label("Workspace").classes("panel-title")
                ui.space()
                with ui.element("div").classes("segmented-control"):
                    for tab, label in (("scene", "Viewport"), ("parameters", "Scene JSON"), ("records", "Records")):
                        active = ctx.state.assistant_tab == tab
                        ui.button(label, on_click=lambda t=tab: (setattr(ctx.state, "assistant_tab", t), ctx.refresh()),
                                  color=None).props("flat dense no-caps").classes(
                            "segmented-btn active" if active else "segmented-btn"
                        )
                c.button("Collapse", toggle_workspace, "last_page", "ghost").props('aria-label="Collapse workspace"').classes("collapse-ws-btn")
            with ui.element("div").classes("assistant-content-body"):
                with ui.element("div").classes("experiment-summary"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(ctx.state.scene["display_name"]).classes("panel-title")
                    if ctx.state.assistant_tab in {"scene", "parameters"}:
                        c.button("Open in Modeling", lambda: ctx.navigate("modeling"), "tune")
                    else:
                        c.button("Open in Simulations", lambda: ctx.navigate("history"), "folder_open")
                if ctx.state.assistant_tab == "scene":
                    views = {}
                    with ui.row().classes("scene-controls"):
                        view_mode_control(ctx, update_previews := (lambda: views["scene"].update()))
                        ui.space()
                        display_range_control(ctx, update_previews)
                        front_control(ctx, lambda: views["scene"])
                        c.icon_button("home", "Reset view", lambda: views["scene"].reset())
                    views["scene"] = ScenePreview(ctx, css_class="assistant-preview scene-3d")
                elif ctx.state.assistant_tab == "parameters":
                    if ctx.state.agent_changes:
                        with ui.expansion("Applied Agent Parameter Changes", icon="difference", value=True).classes("agent-proposal-card"):
                            diff_rows(ctx.state.agent_changes)
                            c.button("Undo Changes", lambda: (ctx.state.undo(), ctx.refresh()), "undo", "ghost")
                    ui.json_editor({"content": {"json": ctx.state.scene}}).props("read-only").classes("assistant-json")
                else:
                    rows = ctx.services.records()
                    if not rows:
                        ui.label("No experiment records yet.").classes("small muted")
                    for row in rows[:30]:
                        with ui.element("div").classes("assistant-record"):
                            ui.icon("folder" if row["kind"] == "model" else "science")
                            with ui.column().classes("gap-0"):
                                ui.label(row["display_name"]).classes("record-name")
                                ui.label(RECORD_KIND_LABELS.get(row["kind"], row["kind"])).classes("small muted")
