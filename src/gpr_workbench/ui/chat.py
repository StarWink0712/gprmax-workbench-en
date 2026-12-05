"""One chat controller and renderer shared by the modeling and assistant pages."""

import asyncio
from copy import deepcopy
from contextlib import aclosing

import httpx
from nicegui import background_tasks, ui

from . import components as c
from ..agent.runtime import DeepAgentRuntime
from .agent_cards import render_activity


class ChatController:
    def __init__(self, ctx):
        self.ctx = ctx
        self.task = None
        self.reply = None
        self.view = None

    @property
    def busy(self):
        return self.task is not None and not self.task.done()

    def reload(self):
        if self.view:
            self.view.header_bar.refresh()
            self.view.messages.refresh()
            self.view.controls.refresh()

    def new(self):
        if self.busy:
            ui.notify("Stop the active response before starting a new chat.")
            return
        state = self.ctx.state
        state.conversation_id = None
        state.messages = []
        self.reload()

    def open(self, identifier):
        if self.busy:
            ui.notify("Stop the active response before switching chats.")
            return
        state = self.ctx.state
        row = next(row for row in self.ctx.services.chats.list() if row["id"] == identifier)
        state.conversation_id = identifier
        state.messages = self.ctx.services.chats.messages(identifier)
        enabled = {item["id"] for item in self.ctx.services.models.all(enabled_only=True)}
        if row["model_id"] in enabled:
            state.selected_model = row["model_id"]
        state.conversation_history = False
        self.ctx.refresh()

    def send(self, prompt):
        prompt = prompt.strip()
        if not prompt or self.busy:
            return
        ctx, state = self.ctx, self.ctx.state
        if not state.selected_model:
            ui.notify("Select a model first, or add a provider in Settings.", position="top")
            return
        try:
            connection = ctx.services.models.get(state.selected_model)
            if not connection["enabled"]:
                raise ValueError("Selected model connection is disabled; choose another model.")
            api_key = ctx.services.models.secret(connection["id"])
        except ValueError as exc:
            ui.notify(str(exc), type="negative")
            return
        if state.conversation_id is None:
            state.conversation_id = ctx.services.chats.create(prompt[:32], state.selected_model)
        identifier = state.conversation_id
        ctx.services.chats.update(identifier, model_id=state.selected_model)
        ctx.services.chats.append(identifier, "user", prompt, "You")
        state.messages = ctx.services.chats.messages(identifier)
        context = dict(scene=deepcopy(state.scene), draft_version=state.version,
                       checks=[dict(path=item.path, message=item.message, severity=item.severity)
                               for item in state.report().issues],
                       execution=ctx.services.execution_context(state.selected_experiment, state.selected_attempt))
        messages = deepcopy(state.messages)
        self.reply = dict(role="assistant", text="", source=connection["name"], status="streaming")
        self.task = background_tasks.create(self.run(connection, api_key, messages, context, identifier))
        if self.view:
            self.view.request.set_value("")
        self.reload()

    async def run(self, connection, api_key, messages, context, identifier):
        status, text = "complete", ""
        try:
            runtime = DeepAgentRuntime(self.ctx.services, self.ctx.state)
            async with aclosing(runtime.stream(connection, api_key, messages, context, identifier)) as events:
                async for event in events:
                    if event["kind"] == "token":
                        text += event["text"]
                        self.reply["text"] = text
                        if self.view and self.view.active_markdown:
                            self.view.active_markdown.set_content(text)
                            self.view.follow_reply()
                    elif event["kind"] in {"tool_start", "tool_end"}:
                        self.reload()
            if not text:
                text = "Tool execution completed. Review the activity cards above."
        except asyncio.CancelledError:
            status = "cancelled"
        except (ValueError, httpx.HTTPError):
            status = "error"
            # Avoid putting request headers or provider error bodies into messages.
            text += "\n\nAgent request failed. Verify base URL, API key, streaming tool-call support, and step limit."
        finally:
            self.ctx.services.chats.append(identifier, "assistant", text,
                                           connection["name"], status)
            if self.ctx.state.conversation_id == identifier:
                self.ctx.state.messages = self.ctx.services.chats.messages(identifier)
            self.reply = None
            self.task = None
            if self.ctx.state.conversation_id == identifier and hasattr(self.ctx, "refresh"):
                self.ctx.refresh()
            else:
                self.reload()

    def stop(self):
        if self.busy:
            self.task.cancel()


class ChatView:
    def __init__(self, ctx, *, compact=False):
        self.ctx = ctx
        self.controller = ctx.chat
        self.controller.view = self
        self.active_markdown = None
        self.compact = compact
        with ui.element("aside").classes("panel agent-panel chat-panel" + (" compact-chat" if compact else "")):
            self.header_bar()
            self.messages()
            with ui.element("div").classes("agent-bottom"):
                with ui.element("div").classes("composer-box"):
                    self.request = ui.textarea(placeholder="Describe your modeling goal, check FDTD dispersion, or analyze radargram echoes...").props(
                        "borderless rows=2 autogrow").classes("chat-input")
                    self.request.on("keydown", lambda: self.controller.send(self.request.value or ""),
                                    js_handler="(e) => {if(e.key==='Enter' && !e.shiftKey && !e.isComposing){e.preventDefault();emit();}}")
                    self.controls()

    @ui.refreshable
    def header_bar(self):
        current = (self.ctx.services.chats.get(self.ctx.state.conversation_id)
                   if self.ctx.state.conversation_id else None)
        with ui.element("div").classes("agent-subbar" if self.compact else "agent-top"):
            if self.compact:
                ui.icon("chat_bubble_outline").classes("muted-icon").style("font-size:15px")
                ui.label(current["title"] if current else "Agent Assistant").classes("agent-subbar-title chat-header-title")
            else:
                ui.icon("auto_awesome").classes("agent-logo")
                ui.label(current["title"] if current else "Agent Assistant").classes("agent-title chat-header-title")
            if current:
                c.icon_button(
                    "drive_file_rename_outline", "Rename conversation",
                    lambda row=current: c.name_dialog(
                        "Rename Conversation", row["title"],
                        lambda name: (self.ctx.services.chats.update(row["id"], title=name.strip() or "New Conversation"),
                                      self.header_bar.refresh()),
                    ),
                )
            ui.space()
            c.icon_button("history", "Conversation history", self.history)
            c.icon_button("add", "New conversation", self.controller.new)

    @ui.refreshable
    def messages(self):
        self.active_markdown = None
        with ui.element("div").classes("agent-messages") as container:
            rows = list(self.ctx.state.messages)
            if self.controller.reply:
                rows.append(self.controller.reply)
            has_activity = bool(self.ctx.state.conversation_id and (
                self.ctx.services.agent_audit.tools(self.ctx.state.conversation_id)
                or self.ctx.services.agent_audit.proposals(self.ctx.state.conversation_id)
            ))
            if not rows and not has_activity:
                with ui.element("div").classes("chat-welcome"):
                    with ui.element("div").classes("welcome-badge"):
                        ui.icon("radar").style("font-size:20px")
                    ui.label("Agent Assistant").classes("welcome-title")
                    ui.label("Inspects scene geometry, FDTD grid checks, and HDF5 outputs. Parameter patches require your review before modifying the draft.").classes("welcome-desc")
                    with ui.element("div").classes("prompt-grid"):
                        for title, subtitle, prompt, icon in [
                            ("Explain Scene", "Media, polarization & geometry", "Explain the physical structure, polarization, and constitutive assumptions of the current scene", "view_in_ar"),
                            ("Check Dispersion", "Verify cell size, PML & time window", "Check whether spatial discretization, PML thickness, and time window satisfy FDTD guidelines", "fact_check"),
                            ("Design Freq Sweep", "Suggest center frequencies", "Recommend a center-frequency parameter sweep for the current target depth and diameter", "tune"),
                            ("Analyze Radargram", "Inspect solver logs & echoes", "Read and analyze the solver log and HDF5 waveform peaks of the selected experiment", "analytics"),
                        ]:
                            with ui.element("button").classes("prompt-card").on(
                                "click", lambda p=prompt: self.controller.send(p)
                            ):
                                ui.icon(icon).classes("prompt-card-icon")
                                with ui.column().classes("gap-0 items-start text-left min-w-0"):
                                    ui.label(title).classes("prompt-card-title")
                                    if not self.compact:
                                        ui.label(subtitle).classes("prompt-card-sub")
            for row in rows:
                with ui.element("div").classes("chat-turn " + row["role"]):
                    source = row.get("source")
                    ui.label("You" if source in {None, ""} else source).classes("agent-caption")
                    md = ui.markdown(row["text"] or "…").classes("chat-markdown")
                    if row.get("status") == "streaming":
                        self.active_markdown = md
                    elif row.get("status") == "cancelled":
                        ui.label("Stopped").classes("small muted")
            render_activity(self.ctx)
            ui.timer(.1, lambda: ui.run_javascript(
                f"const box=document.getElementById('c{container.id}');if(box) box.scrollTop=box.scrollHeight;"
            ), once=True)

    def follow_reply(self):
        # Follow new tokens only while the reader remains near the latest turn.
        if self.active_markdown:
            self.active_markdown.client.run_javascript(f"""
                const md = document.getElementById('c{self.active_markdown.id}');
                const box = md?.closest('.agent-messages');
                if (box && box.scrollHeight - box.scrollTop - box.clientHeight < 120)
                    box.scrollTop = box.scrollHeight;
            """)

    @ui.refreshable
    def controls(self):
        ctx = self.ctx
        models = ctx.services.models.all(enabled_only=True)
        options = {row["id"]: row["name"] for row in models}
        options["__manage__"] = "Manage model connections..."
        if ctx.state.selected_model not in options:
            ctx.state.selected_model = None

        def select(event):
            if event.value == "__manage__":
                ctx.navigate("settings")
                return
            ctx.state.selected_model = event.value
            ctx.services.save_preferences({"selected_model": event.value})

        with ui.element("div").classes("composer-toolbar"):
            current_label = options.get(ctx.state.selected_model) or "Select model..."
            selector = ui.select(options, value=ctx.state.selected_model, on_change=select).props(
                'borderless dense options-dense hide-bottom-space popup-content-class="model-selector-menu" '
                f'aria-label="Model" display-value="{current_label}"').classes("model-selector")
            if self.controller.busy:
                selector.disable()
                c.icon_button("stop", "Stop response", self.controller.stop).classes("send-button")
            else:
                c.icon_button("arrow_upward", "Send message",
                              lambda: self.controller.send(self.request.value or "")).classes("send-button")

    def history(self):
        with ui.dialog() as dialog, ui.card().classes("wb-dialog conversation-dialog"):
            with ui.row().classes("w-full items-center"):
                ui.label("Conversation History").classes("dialog-title")
                ui.space()
                c.icon_button("close", "Close conversation history", dialog.close)
            search = c.text_input("Filter conversations", placeholder="Search by title")

            @ui.refreshable
            def rows():
                items = self.ctx.services.chats.list(search.value or "")
                if not items:
                    ui.label("No saved conversations yet. Start a chat to view and rename history here.").classes("small muted py-4")
                    return
                with ui.column().classes("w-full gap-1 max-h-80 overflow-auto"):
                    for row in items:
                        with ui.row().classes("conversation-row"):
                            def open_chat(identifier=row["id"]):
                                dialog.close()
                                self.controller.open(identifier)
                            c.button(row["title"], open_chat, "chat_bubble_outline", "ghost").classes("conversation-title")
                            c.button(
                                "Rename",
                                lambda r=row: c.name_dialog(
                                    "Rename Conversation", r["title"],
                                    lambda name: (
                                        self.ctx.services.chats.update(r["id"], title=name.strip() or "New Conversation"),
                                        rows.refresh(),
                                        self.header_bar.refresh(),
                                    ),
                                ),
                                "drive_file_rename_outline", "ghost",
                            ).classes("conv-action-btn")
                            def export(r=row):
                                text = "# " + r["title"] + "\n\n" + "\n\n".join(
                                    f"**{item['source'] or item['role']}**\n\n{item['text']}"
                                    for item in self.ctx.services.chats.messages(r["id"]))
                                ui.download(text.encode(), "conversation.md", "text/markdown")
                            c.icon_button("download", "Export Markdown", export)
                            def remove_chat(r=row):
                                self.ctx.services.delete_conversation(r["id"])
                                if self.ctx.state.conversation_id == r["id"]:
                                    self.ctx.state.conversation_id = None
                                    self.ctx.state.messages = []
                                    self.controller.reload()
                                rows.refresh()
                            c.icon_button("delete_outline", "Delete conversation", remove_chat)
            search.on_value_change(lambda: rows.refresh())
            rows()
        dialog.open()
