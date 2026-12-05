"""Unified application shell; each connected client owns its editing state."""

from nicegui import ui

from . import components as c
from .pages import assistant, history, modeling, resources, results, settings
from .chat import ChatController, ChatView
from .state import WorkbenchState, initial_scene


PAGES = {
    "modeling": ("Modeling", "view_in_ar", modeling.render),
    "assistant": ("Assistant", "auto_awesome", assistant.render),
    "history": ("Simulations", "science", history.render),
    "results": ("Results", "show_chart", results.render),
    "resources": ("Resources", "memory", resources.render),
    "settings": ("Settings", "settings", settings.render),
}

PAGE_SUBTITLES = {
    "modeling": "FDTD geometry, constitutive properties & parameter sweeps",
    "assistant": "Scene-aware reasoning, parameter proposals & solver evidence",
    "history": "Serial solver queue, execution attempts & live engine logs",
    "results": "Raw HDF5 radargrams, GPR signal processing & data export",
    "resources": "Host compute load, disk headroom & isolated worker status",
    "settings": "Model endpoints, web search, Agent skills & UI preferences",
}


class WorkbenchShell:
    def __init__(self, services, state=None):
        self.services = services
        self.state = state or WorkbenchState()
        self.chat = ChatController(self)
        self.active_tab_controls = None

    def render(self):
        ui.link("Skip to workspace", "#main-content").classes("skip-link")
        self.dark_mode = ui.dark_mode(self.state.theme == "dark")
        with ui.element("div").classes(f"app-layout theme-{self.state.theme}") as self.layout:
            with ui.element("aside").classes("sidebar").props('aria-label="Primary navigation"'):
                with ui.element("div").classes("brand"):
                    ui.html(
                        '<svg viewBox="0 0 36 36" class="brand-mark" aria-hidden="true">'
                        '<rect x="3" y="3" width="30" height="30" rx="8" fill="currentColor" fill-opacity="0.11" stroke="currentColor" stroke-width="1.5"/>'
                        '<path d="M8 12.5H28M8 18C11.5 18 13.5 14.5 18 14.5C22.5 14.5 24.5 18 28 18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"/>'
                        '<path d="M9.5 24.5C12.8 21 15.3 19.5 18 19.5C20.7 19.5 23.2 21 26.5 24.5" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-opacity="0.72"/>'
                        '<circle cx="18" cy="24.5" r="2" fill="currentColor"/>'
                        '</svg>', sanitize=False,
                    )
                    ui.label("GPR LAB").classes("brand-caption")
                self.navigation()
                with ui.element("div").classes("sidebar-bottom"):
                    c.icon_button("dark_mode", "Toggle light / dark theme", self.toggle_theme)
            with ui.element("main").classes("app-main"):
                self.topbar()
                with ui.element("div").classes("workspace").props('id="main-content"'):
                    self.content()

    @ui.refreshable
    def navigation(self):
        with ui.element("div").classes("nav-items"):
            for key, (title, icon, _) in PAGES.items():
                ui.button(title, icon=icon, on_click=lambda target=key: self.navigate(target), color=None).props(
                    f'flat no-caps aria-label="{title}"'
                ).classes("nav-button active" if self.state.page == key else "nav-button")

    @ui.refreshable
    def topbar(self):
        self.active_tab_controls = None
        with ui.element("header").classes("topbar"):
            if self.state.page == "modeling":
                with ui.element("div").classes("topbar-tabs-wrap"):
                    with ui.element("div").classes("topbar-section-tag"):
                        ui.icon("view_in_ar").classes("topbar-section-icon")
                        ui.label("Modeling").classes("page-title topbar-page-title")
                    with ui.element("div").classes("model-tablist").props('aria-label="Open model tabs"'):
                        for draft in self.state.draft_tabs():
                            key = draft["draft_id"]
                            active = key == self.state.draft_id
                            name = draft["scene"]["display_name"]
                            with ui.element("div").classes("model-tab active" if active else "model-tab"):
                                tab_btn = c.button(name, lambda k=key: c.safe_action(lambda: self.switch_model_tab(k)),
                                                   None, "ghost").props(f'aria-pressed="{str(active).lower()}"')
                                dot = ui.element("span").classes("model-tab-dirty").props('title="Unsaved changes"')
                                if active:
                                    dot.bind_visibility_from(self.state, "dirty")
                                else:
                                    dot.set_visibility(draft["dirty"])
                                close = c.icon_button("close", f"Close model {name}",
                                                      lambda k=key: c.safe_action(lambda: self.close_model_tab(k))).classes("tab-close-btn")
                                if active:
                                    self.active_tab_controls = (tab_btn, close)
                    with ui.element("div").classes("tabstrip-actions"):
                        c.icon_button("add", "New model tab", self.new_model_dialog)
                        c.icon_button("folder_open", "Open saved model", self.open_model_dialog)
            else:
                with ui.element("div").classes("topbar-title-group"):
                    ui.label(PAGES[self.state.page][0]).classes("page-title topbar-page-title")
                    ui.element("span").classes("topbar-divider")
                    ui.label(PAGE_SUBTITLES[self.state.page]).classes("topbar-subtitle")
            with ui.element("div").classes("topbar-right"):
                if self.state.page != "modeling":
                    c.icon_button("folder_open", "Open saved model", self.open_model_dialog)
                    c.icon_button("add", "New model draft", self.new_model_dialog)
                with ui.element("div").classes("engine-pill mono").props('title="Isolated local solver worker"'):
                    ui.element("span").classes("engine-dot")
                    ui.label("gprMax 4.0.2")
                with ui.element("div").classes("theme-switch").props('role="group" aria-label="Theme switcher"'):
                    for mode, tip, icon in (("light", "Light mode", "light_mode"), ("dark", "Dark mode", "dark_mode")):
                        active = self.state.theme == mode
                        btn = ui.button(icon=icon, on_click=lambda m=mode: self.set_theme(m), color=None).props(
                            f'flat dense round aria-label="{tip}" aria-pressed="{str(active).lower()}"'
                        ).classes("theme-switch-btn active" if active else "theme-switch-btn")
                        with btn:
                            ui.tooltip(tip)

    @ui.refreshable
    def content(self):
        PAGES[self.state.page][2](self)

    def navigate(self, page):
        self.state.page = page
        self.refresh()

    def refresh(self):
        self.chat.view = None
        self.topbar.refresh()
        self.content.refresh()
        self.navigation.refresh()

    def agent_panel(self):
        ChatView(self, compact=True)

    def set_theme(self, theme: str):
        if theme not in {"light", "dark"} or self.state.theme == theme:
            return
        self.state.theme = theme
        self.dark_mode.set_value(self.state.theme == "dark")
        self.layout.classes(replace=f"app-layout theme-{self.state.theme}")
        self.services.save_preferences({"theme": self.state.theme})
        self.topbar.refresh()
        if self.state.page in {"modeling", "assistant", "results"}:
            self.chat.view = None
            self.content.refresh()

    def toggle_theme(self):
        self.set_theme("dark" if self.state.theme == "light" else "light")

    def experiment_dialog(self):
        if not self.state.draft_order:
            self.open_model_dialog()
            return
        with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
            ui.label("Stage Experiment").classes("dialog-title")
            name = c.text_input("Experiment Name", self.state.scene["display_name"])
            with ui.row().classes("dialog-actions"):
                c.button("Cancel", dialog.close)
                def save():
                    result = c.safe_action(lambda: self.services.create_experiment(self.state, name.value),
                                           "Experiment staged")
                    if result:
                        dialog.close()
                        self.navigate("history")
                c.button("Save Experiment", save, "playlist_add", "primary")
        dialog.open()

    def new_model_dialog(self):
        with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
            ui.label("New Model Draft").classes("dialog-title")
            name = c.text_input("Model Name", "New GPR Model")
            with ui.row().classes("dialog-actions"):
                c.button("Cancel", dialog.close)
                def create():
                    from ..models import normalize_name
                    scene = initial_scene()
                    scene["display_name"] = normalize_name(name.value)
                    self.add_model_tab(scene)
                    dialog.close()
                    self.navigate("modeling")
                    return True
                c.button("Create Draft", lambda: c.safe_action(create), "add", "primary")
        dialog.open()

    def open_model_dialog(self):
        rows = self.services.records("model")
        with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
            ui.label("Open Saved Model").classes("dialog-title")
            if not rows:
                ui.label("No saved models yet.").classes("muted")
            for record in rows:
                def open_record(identifier=record["id"]):
                    result = c.safe_action(lambda: self.open_saved_model(identifier))
                    if result:
                        dialog.close()
                        self.navigate("modeling")
                c.button(record["display_name"], open_record, "folder_open").classes("w-full")
            c.button("Close", dialog.close).classes("self-end")
        dialog.open()

    def check_draft_switch(self):
        if self.chat.busy:
            raise ValueError("Wait for the current Agent response to finish or stop it first.")

    def add_model_tab(self, scene, revision=None):
        self.check_draft_switch()
        if revision:
            for tab in self.state.draft_tabs():
                if tab["opened_configuration"] == revision["id"]:
                    self.state.switch_draft(tab["draft_id"])
                    return
        draft = WorkbenchState()
        draft.replace_scene(scene, saved_revision=revision)
        draft.opened_configuration = revision["id"] if revision else None
        draft.modeling_tab = "agent" if self.state.show_agent else "parameters"
        self.state.add_draft(draft)

    def open_saved_model(self, identifier):
        self.check_draft_switch()
        for tab in self.state.draft_tabs():
            if tab["model_id"] == identifier and not tab["opened_configuration"]:
                self.state.switch_draft(tab["draft_id"])
                return True
        draft = WorkbenchState()
        self.services.open_model(draft, identifier)
        draft.modeling_tab = "agent" if self.state.show_agent else "parameters"
        self.state.add_draft(draft)
        return True

    def switch_model_tab(self, identifier):
        if identifier == self.state.draft_id:
            return
        self.check_draft_switch()
        self.state.switch_draft(identifier)
        self.refresh()

    def close_model_tab(self, identifier):
        self.check_draft_switch()
        tab = next((tab for tab in self.state.draft_tabs() if tab["draft_id"] == identifier), None)
        if tab is None:
            return

        def close():
            self.check_draft_switch()
            self.state.close_draft(identifier)
            self.refresh()

        if not tab["dirty"]:
            close()
            return
        with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
            ui.label(f'Discard unsaved changes to "{tab["scene"]["display_name"]}"?').classes("dialog-title")
            with ui.row().classes("dialog-actions"):
                c.button("Cancel", dialog.close)
                c.button("Discard Changes", lambda: c.safe_action(lambda: (close(), dialog.close())), "close")
        dialog.open()
