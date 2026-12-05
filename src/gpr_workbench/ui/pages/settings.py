from nicegui import ui
from .. import components as c
from ..terms import (
    AGENT_TOOL_GROUP_LABELS, BUILTIN_SKILL_LABELS, PROVIDER_DISPLAY_NAMES,
    REGION_DISPLAY_NAMES, SEARCH_MODE_LABELS,
)
from ...agent.config import TOOL_GROUPS, BUILTIN_SKILLS
from ...agent.providers import MODEL_GROUPS, MODEL_PRESETS
from ...agent.search import CUSTOM_ENDPOINTS, PROVIDERS, SEARCH_MODES, validate_endpoint


def _provider_options():
    return {
        name: f"{PROVIDER_DISPLAY_NAMES.get(name, name)} · {REGION_DISPLAY_NAMES.get(region, region)}"
        for region, group in MODEL_GROUPS.items()
        for name in group
    }


def agent_settings(ctx):
    config = ctx.services.agent_config.load()
    with ui.element("div").classes("panel settings-card"):
        c.panel_heading("Agent Tools & Execution Limits", subtitle="Configure domain tool groups, built-in skills, and per-turn recursion limit for Deep Agents", icon="extension")
        with ui.element("div").classes("settings-fields"):
            ui.label("Domain Tool Groups").classes("field-section")
            groups = {key: ui.checkbox(AGENT_TOOL_GROUP_LABELS.get(key, label), value=key in config.tool_groups)
                      for key, label in TOOL_GROUPS.items()}
            ui.label("Built-in Skills").classes("field-section")
            skills = {key: ui.checkbox(BUILTIN_SKILL_LABELS.get(key, label), value=key in config.skills)
                      for key, label in BUILTIN_SKILLS.items()}
            directories = ui.textarea("Local Skill Directories", value="\n".join(config.skill_directories),
                                      placeholder="One directory per line, containing SKILL.md or skill subdirectories").props(
                                          "outlined rows=2").classes("wb-field")
            limit = ui.number("Max Steps per Turn", value=config.recursion_limit, min=8, max=200,
                              precision=0).props("outlined dense hide-bottom-space").classes("wb-field")
            def save():
                c.safe_action(lambda: ctx.services.agent_config.save(dict(
                    tool_groups=[k for k, checkbox in groups.items() if checkbox.value],
                    skills=[k for k, checkbox in skills.items() if checkbox.value],
                    skill_directories=[v.strip() for v in directories.value.splitlines() if v.strip()],
                    recursion_limit=int(limit.value or 60))), "Agent configuration saved")
            with ui.row().classes("settings-footer"):
                c.button("Save Agent Settings", save, "save", "primary")


def search_settings(ctx):
    store = ctx.services.agent_config
    config = store.load()
    search_choices = {key: SEARCH_MODE_LABELS.get(key, label) for key, label in SEARCH_MODES.items()}
    with ui.element("div").classes("panel settings-card"):
        c.panel_heading("Web & Literature Search", subtitle="Disabled by default; follow official model provider credentials or configure a dedicated search API", icon="travel_explore")
        with ui.element("div").classes("settings-fields"):
            mode = c.select("Search Provider", search_choices, config.web_provider if config.web_enabled else "off")
            endpoint = c.text_input("Search Endpoint URL", placeholder="https://example.com/search")
            model = c.text_input("Search Model")
            key = ui.input("Search API Key", password=True, password_toggle_button=True,
                           placeholder="Leave blank to keep existing key").props("outlined dense hide-bottom-space").classes("wb-field")
            remember = ui.checkbox("Remember key in system keychain", value=True)
            details = ui.label().classes("small muted")

            def update_fields():
                selected = mode.value
                service = PROVIDERS.get(selected)
                same_service = selected == config.web_provider
                endpoint.set_visibility(selected in CUSTOM_ENDPOINTS)
                endpoint.set_value(config.web_endpoint if same_service else "")
                model.set_visibility(bool(service and service.model))
                model.set_value((config.web_model if same_service else "") or (service.model if service else ""))
                key.set_visibility(service is not None)
                key.set_value("")
                remember.set_visibility(service is not None)
                if selected == "follow":
                    choices = ", ".join(
                        PROVIDER_DISPLAY_NAMES.get(item.model_provider, item.model_provider)
                        for item in PROVIDERS.values() if item.model_provider
                    )
                    details.set_text(f"Supported official providers: {choices}")
                elif selected == "searxng":
                    details.set_text("Enter a SearXNG /search URL with JSON format enabled; API key is optional.")
                elif selected == "custom":
                    details.set_text("Accepts POST JSON {query, max_results}; returns {results: [{title, url, content}]}. API key is optional.")
                else:
                    details.set_text("")
                details.set_visibility(selected in {*CUSTOM_ENDPOINTS, "follow"})

            def save():
                def persist():
                    selected = mode.value
                    address = endpoint.value.strip() if selected in CUSTOM_ENDPOINTS else ""
                    if selected in CUSTOM_ENDPOINTS:
                        validate_endpoint(address)
                    if selected in PROVIDERS:
                        store.set_web_secret(selected, key.value or "", remember.value, endpoint=address)
                    return store.save(dict(web_enabled=selected != "off", web_provider=selected,
                                           web_endpoint=address, web_model=model.value.strip()))
                result = c.safe_action(persist, "Search settings saved")
                if result is not None:
                    key.set_value("")

            mode.on_value_change(update_fields)
            update_fields()
            with ui.row().classes("settings-footer"):
                c.button("Save Search Settings", save, "save", "primary")


def model_dialog(ctx, row=None):
    address, model_id = MODEL_PRESETS["OpenAI"]
    row = row or dict(name="OpenAI", provider="OpenAI", model=model_id, base_url=address, enabled=True)
    options = _provider_options()
    with ui.dialog() as dialog, ui.card().classes("wb-dialog"):
        ui.label("Edit Model Connection" if row.get("id") else "Add Model Connection").classes("dialog-title")
        provider = ui.select({**({row["provider"]: PROVIDER_DISPLAY_NAMES.get(row["provider"], row["provider"])}
                                 if row["provider"] not in options else {}),
                              **options}, label="Provider Preset", value=row["provider"], with_input=True
                             ).props("outlined dense options-dense").classes("wb-field")
        name = c.text_input("Display Name", row["name"])
        model = c.text_input("Model ID", row["model"])
        url = c.text_input("Base URL", row["base_url"])

        def preset(event):
            if event.value in MODEL_PRESETS:
                address, identifier = MODEL_PRESETS[event.value]
                name.set_value("" if event.value == "Custom Endpoint" else PROVIDER_DISPLAY_NAMES.get(event.value, event.value))
                model.set_value(identifier)
                url.set_value(address)
                key.set_value("")
                model.props["placeholder"] = (
                    "Model ID or Endpoint ID" if event.value == "Volcengine Ark / Doubao" else "Model ID")
                url.props["placeholder"] = (
                    "https://<resource>.openai.azure.com/openai/v1" if event.value == "Azure OpenAI" else "")
        provider.on_value_change(preset)
        key = ui.input("API Key", password=True, password_toggle_button=True,
                       placeholder="Leave blank to keep existing key").props("outlined dense").classes("wb-field")
        remember = ui.checkbox("Remember key in system keychain", value=True)
        enabled = ui.switch("Show in chat model selector", value=row["enabled"])
        with ui.row().classes("dialog-actions"):
            c.button("Cancel", dialog.close)
            def save():
                result = c.safe_action(lambda: ctx.services.models.save(
                    name=name.value, provider=provider.value, model=model.value,
                    base_url=url.value, api_key=key.value or "", remember_key=remember.value,
                    enabled=enabled.value, identifier=row.get("id")), "Model connection saved")
                if result:
                    if result["enabled"]:
                        ctx.state.selected_model = result["id"]
                        ctx.services.save_preferences({"selected_model": result["id"]})
                    key.set_value("")
                    dialog.close()
                    ctx.refresh()
            c.button("Save Connection", save, "save", "primary")
    dialog.open()


def render(ctx):
    with ui.element("div").classes("settings-shell"):
        with ui.tabs(value=ctx.state.settings_tab, on_change=lambda e: setattr(ctx.state, "settings_tab", e.value)
                     ).props("dense align=left no-caps").classes("settings-tabs w-full") as tabs:
            ui.tab("models", "Model Providers", "hub")
            ui.tab("search", "Web Search", "travel_explore")
            ui.tab("agent", "Agent & Skills", "extension")
            ui.tab("workbench", "Preferences", "tune")
        with ui.tab_panels(tabs, value=ctx.state.settings_tab, keep_alive=True).classes("settings-content w-full"):
            with ui.tab_panel("models").classes("settings-tab-panel"):
                with ui.element("div").classes("panel settings-card"):
                    with ui.element("div").classes("panel-heading justify-between"):
                        with ui.column().classes("gap-0"):
                            ui.label("LLM Inference Connections").classes("panel-title")
                            ui.label("OpenAI-compatible streaming Chat Completions with tool calling; API keys stay in the OS keychain").classes("small muted")
                        c.button("Add Model", lambda: model_dialog(ctx), "add", "primary")
                    with ui.element("div").classes("settings-fields"):
                        rows = ctx.services.models.all()
                        if not rows:
                            c.empty_state("hub", "No Model Connections Configured", "Connect OpenAI, DeepSeek, Claude, Gemini, or a local server (Ollama / vLLM) to enable the Agent Assistant.",
                                          ("Add First Model", lambda: model_dialog(ctx)))
                        for row in rows:
                            with ui.element("div").classes("provider-row"):
                                ui.icon("hub").classes("provider-icon")
                                with ui.column().classes("gap-0 provider-details"):
                                    ui.label(row["name"]).classes("panel-title")
                                    prov_label = PROVIDER_DISPLAY_NAMES.get(row["provider"], row["provider"])
                                    ui.label(f'{prov_label} · {row["model"]}').classes("small muted mono")
                                c.badge("Enabled" if row["enabled"] else "Disabled", "success" if row["enabled"] else "neutral")
                                c.icon_button("edit", f'Edit connection {row["name"]}', lambda r=row: model_dialog(ctx, r))
            with ui.tab_panel("search").classes("settings-tab-panel"):
                search_settings(ctx)
            with ui.tab_panel("agent").classes("settings-tab-panel"):
                agent_settings(ctx)
            with ui.tab_panel("workbench").classes("settings-tab-panel"):
                with ui.element("div").classes("panel settings-card"):
                    c.panel_heading("Interface & Workspace Preferences", subtitle="Switch between Light Instrument and Dark Workstation themes; layout preferences persist locally", icon="tune")
                    with ui.element("div").classes("settings-fields"):
                        c.text_input("Active Data Directory", str(ctx.services.data_directory)).disable()
                        agent = ui.switch("Open right-hand Agent tab by default in Modeling", value=ctx.state.show_agent)
                        c.select("Visual Theme", {"light": "Light Instrument (COMSOL / Linear)",
                                                  "dark": "Dark Workstation (Blender / Modern EDA)"},
                                 ctx.state.theme, lambda e: ctx.set_theme(e.value))
                        with ui.row().classes("settings-footer"):
                            c.button("Save Preferences", lambda: c.safe_action(
                                lambda: (setattr(ctx.state, "show_agent", agent.value),
                                         ctx.services.save_preferences({"show_agent": agent.value})), "Preferences saved"),
                                     "save", "primary")
