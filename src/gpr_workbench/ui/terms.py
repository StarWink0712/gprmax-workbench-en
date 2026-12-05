"""Standard GPR and gprMax display labels and formatting helpers for UI presentation."""

from ..agent.config import BUILTIN_SKILLS, TOOL_GROUPS
from ..agent.providers import MODEL_GROUPS, MODEL_PRESETS
from ..agent.search import SEARCH_MODES
from ..agent.tools import LABELS as AGENT_TOOL_LABELS
from ..engine.scheduler import LABELS as STATUS_LABELS

__all__ = [
    "AGENT_TOOL_GROUP_LABELS",
    "AGENT_TOOL_LABELS",
    "ARTIFACT_KIND_LABELS",
    "BUILTIN_SKILL_LABELS",
    "PROVIDER_DISPLAY_NAMES",
    "RECORD_KIND_LABELS",
    "REGION_DISPLAY_NAMES",
    "SEARCH_MODE_LABELS",
    "STATUS_LABELS",
    "format_issue_message",
    "normalize_result_labels",
    "translate_compiler_error",
    "translate_ui_error",
]

RECORD_KIND_LABELS = {
    "model": "Model",
    "simulation": "Single Run",
    "collection": "Parameter Sweep",
    "member": "Sweep Member",
}

ARTIFACT_KIND_LABELS = {
    "single_trace": "Single-trace output (.h5)",
    "merged_bscan": "Merged B-scan (bscan.out)",
    "geometry_view": "Geometry view (.vtkhdf)",
    "field_snapshot": "Field snapshot",
}

AGENT_TOOL_GROUP_LABELS = dict(TOOL_GROUPS)
BUILTIN_SKILL_LABELS = dict(BUILTIN_SKILLS)
PROVIDER_DISPLAY_NAMES = {name: name for name in MODEL_PRESETS}
REGION_DISPLAY_NAMES = {region: region for region in MODEL_GROUPS}
SEARCH_MODE_LABELS = dict(SEARCH_MODES)


def format_issue_message(issue) -> str:
    """Return the human-readable validation message emitted by SceneConfig / check_scene."""
    return getattr(issue, "message", "") or "Invalid field value; check parameter syntax and units."


def normalize_result_labels(result: dict) -> dict:
    """Use standard GPR axis titles and units for HDF5 or synthetic results."""
    out = dict(result)
    x_label = out.get("x_label", "")
    if x_label.startswith("Rx ") and x_label.endswith(" / mm"):
        axis = x_label[3:4]
        out["x_label"] = f"Rx {axis} (mm)"
    return out


def translate_compiler_error(message: str) -> str:
    """Format compiler ValueError messages for the Modeling .in preview pane."""
    if message.startswith("Scene validation failed"):
        return "Scene validation failed. Review the Validation tab for details."
    return message


def translate_ui_error(message: str) -> str:
    """Pass through backend error messages for UI notifications."""
    return message
