"""Client-scoped editing state and reversible, versioned draft changes."""

import json
from copy import deepcopy
from dataclasses import dataclass, field
from importlib.resources import files
from typing import ClassVar
from uuid import uuid4

from ..validation import check_scene


def initial_scene() -> dict:
    return json.loads(files("gpr_workbench").joinpath("data/example_scene.json").read_text("utf-8"))


@dataclass
class WorkbenchState:
    DRAFT_FIELDS: ClassVar[tuple[str, ...]] = (
        "draft_id", "scene", "model_id", "saved_revision", "version", "selection", "dirty",
        "undo_stack", "agent_changes", "agent_proposal_id", "batch_parameter", "batch_values",
        "batch_unit", "batch_name", "batch_candidates", "batch_rows", "batch_mode",
        "preview_span_mm", "preview_mode", "preview_camera", "modeling_tab", "dock_open",
        "observation_tab", "opened_configuration",
    )
    draft_id: str = field(default_factory=lambda: uuid4().hex)
    agent_changes: list[dict] = field(default_factory=list)
    agent_proposal_id: str | None = None
    preview_span_mm: float = 300
    preview_mode: str = "3d"
    preview_camera: dict | None = None
    scene: dict = field(default_factory=initial_scene)
    page: str = "modeling"
    selection: tuple[str, int | None] = ("geometry", 1)
    version: int = 1
    model_id: str | None = None
    saved_revision: dict | None = None
    show_agent: bool = False
    inspector_tab: str = "parameters"
    dirty: bool = False
    undo_stack: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    conversation_id: str | None = None
    selected_model: str | None = None
    theme: str = "dark"
    layout: dict = field(default_factory=lambda: {
        "object-width": 232, "agent-width": 356, "content-width": 56, "bscan-width": 60,
    })
    assistant_tab: str = "scene"
    assistant_workspace_open: bool = True
    conversation_history: bool = False
    batch_parameter: str = "waveforms.0.freq"
    batch_values: str = "600, 800, 1000"
    batch_unit: str = "MHz"
    batch_name: str = "Buried Pipe · Center Frequency Sweep"
    batch_candidates: list[dict] = field(default_factory=list)
    batch_rows: list[dict] = field(default_factory=list)
    batch_mode: str = "product"
    modeling_tab: str = "parameters"
    dock_open: bool = False
    observation_tab: str = "checks"
    selected_experiment: str | None = None
    selected_attempt: str | None = None
    result_attempt: str | None = None
    result_channel: str | None = None
    settings_tab: str = "models"
    opened_configuration: str | None = None
    inactive_drafts: dict[str, dict] = field(default_factory=dict)
    draft_order: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.draft_order.append(self.draft_id)

    def _draft_values(self):
        return {key: getattr(self, key) for key in self.DRAFT_FIELDS}

    def draft_tabs(self):
        return [self._draft_values() if key == self.draft_id else self.inactive_drafts[key]
                for key in self.draft_order]

    def _activate(self, draft):
        for key in self.DRAFT_FIELDS:
            setattr(self, key, draft[key])

    def add_draft(self, draft):
        if self.draft_order:
            self.inactive_drafts[self.draft_id] = self._draft_values()
        self.draft_order.append(draft.draft_id)
        self._activate(draft._draft_values())

    def switch_draft(self, key):
        if key in self.inactive_drafts:
            self.inactive_drafts[self.draft_id] = self._draft_values()
            self._activate(self.inactive_drafts.pop(key))

    def close_draft(self, key):
        if key not in self.draft_order:
            return
        index = self.draft_order.index(key)
        self.draft_order.remove(key)
        if key != self.draft_id:
            self.inactive_drafts.pop(key)
        elif self.draft_order:
            self._activate(self.inactive_drafts.pop(self.draft_order[min(index, len(self.draft_order) - 1)]))
        else:
            self._activate(WorkbenchState()._draft_values())

    def remember(self):
        self.undo_stack.append(deepcopy(self.scene))
        self.undo_stack = self.undo_stack[-50:]

    def set_value(self, path: str, value):
        parts = path.split(".")
        target = self.scene
        for part in parts[:-1]:
            target = target[int(part)] if isinstance(target, list) else target.setdefault(part, {})
        key = int(parts[-1]) if isinstance(target, list) else parts[-1]
        current = target.get(key) if isinstance(target, dict) else target[key]
        if current == value:
            return
        self.remember()
        self.agent_changes.clear()
        self.agent_proposal_id = None
        target[key] = value
        self.version += 1
        self.dirty = True
        self.batch_candidates.clear()

    def replace_scene(self, scene: dict, *, model_id=None, saved_revision=None):
        # Undo belongs to one model draft; opening another model starts a new history.
        self.undo_stack.clear()
        key = uuid4().hex
        if self.draft_id in self.draft_order:
            self.draft_order[self.draft_order.index(self.draft_id)] = key
        elif not self.draft_order:
            self.draft_order.append(key)
        self.draft_id = key
        self.opened_configuration = None
        self.agent_changes.clear()
        self.agent_proposal_id = None
        self.scene = deepcopy(scene)
        self.version += 1
        self.dirty = False
        self.model_id = model_id
        self.saved_revision = saved_revision
        self.batch_candidates.clear()
        self.selection = ("domain", None)
        self.batch_rows.clear()
        self.modeling_tab = "parameters"

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.scene = self.undo_stack.pop()
        self.agent_changes.clear()
        self.agent_proposal_id = None
        section, index = self.selection
        if index is not None and index >= len(self.scene.get(section, [])):
            self.selection = ("domain", None)
        self.version += 1
        self.dirty = True
        self.batch_candidates.clear()
        return True

    def report(self):
        return check_scene(self.scene)

    def add_object(self, section: str, kind: str | None = None):
        self.remember()
        self.agent_changes.clear()
        self.agent_proposal_id = None
        existing = {entry.get("id") for entry in self.scene.get(section, [])}
        index = len(self.scene.setdefault(section, [])) + 1
        identifier = f"{kind or section}_{index}"
        while identifier in existing:
            index += 1
            identifier = f"{kind or section}_{index}"
        definitions = {
            "materials": {"id": identifier, "display_name": "New Material", "er": 4, "se": 0,
                          "mr": 1, "sm": 0, "provenance": "User-entered initial assumption (unverified)"},
            "waveforms": {"id": identifier, "wave_type": "ricker", "amp": 1, "freq": "800 MHz"},
            "sources": {"kind": "hertzian_dipole", "position": ["100 mm", "420 mm", "inf"],
                        "polarisation": "z", "waveform_id": (self.scene.get("waveforms") or [{}])[0].get("id", "")},
            "receivers": {"id": identifier, "position": ["120 mm", "420 mm", "inf"], "outputs": ["Ez"]},
            "geometry": {
                "kind": kind or "box", "id": identifier, "display_name": "New Target",
                "material_id": "pec",
                **({"center": ["300 mm", "200 mm", "inf"], "radius": "30 mm"} if kind == "sphere"
                   else {"p1": ["200 mm", "100 mm", 0], "p2": ["300 mm", "200 mm", "inf"]}),
                **({"radius": "30 mm"} if kind == "cylinder" else {}),
            },
        }
        if section not in definitions:
            raise ValueError("Unsupported object category")
        self.scene[section].append(definitions[section])
        self.selection = (section, len(self.scene[section]) - 1)
        self.version += 1
        self.dirty = True
        self.batch_candidates.clear()

    def remove_selected(self):
        section, index = self.selection
        if index is None:
            raise ValueError("Core model configuration sections cannot be deleted")
        self.remember()
        self.agent_changes.clear()
        self.agent_proposal_id = None
        self.scene[section].pop(index)
        self.selection = ("domain", None)
        self.version += 1
        self.dirty = True
        self.batch_candidates.clear()
