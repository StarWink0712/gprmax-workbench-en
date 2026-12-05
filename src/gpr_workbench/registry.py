"""Official capability metadata, separate from executable semantic rules."""

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any


@lru_cache(maxsize=1)
def _load() -> dict:
    return json.loads(files("gpr_workbench").joinpath("data/official_registry.json").read_text("utf-8"))


def catalogue() -> dict:
    # Callers must not change process-wide metadata through a returned dictionary.
    return json.loads(json.dumps(_load(), ensure_ascii=False))


def api_entry(api_id: str) -> dict:
    for entry in _load()["python_api"]:
        if entry["id"] == api_id:
            return json.loads(json.dumps(entry, ensure_ascii=False))
    raise ValueError(f"Unknown official API entry: {api_id}")


def structural_issues(api_id: str, parameters: dict[str, Any]) -> list[dict]:
    entry = api_entry(api_id)
    issues = []
    if entry["role"] == "result":
        issues.append({"severity": "error", "field": "",
                       "message": "This entry is a solver result structure and cannot be used as a scene input object."})
    known = {field["name"] for field in entry["parameters"]}
    if not entry["accepts_kwargs"] or entry["allowed_kwargs"] is not None:
        for key in sorted(parameters.keys() - known):
            issues.append({"severity": "error", "field": key, "message": f"Parameter '{key}' is not accepted."})
    for field in entry["parameters"]:
        if field["required"] is True and field["name"] not in parameters:
            issues.append({"severity": "error", "field": field["name"], "message": "Missing required constructor parameter."})
    issues.append({
        "severity": "warning", "field": "",
        "message": "Only constructor parameter structure was checked; types, conditional requirements, references, and advanced physics rules are not yet fully implemented.",
    })
    return issues


def coverage() -> dict:
    data = _load()
    return {
        "engine_version": data["baseline"]["version"],
        "hash_commands": len(data["hash_commands"]),
        "primary_api_entries": len(data["python_api"]),
        "documented_members": len(data["documented_api_members"]),
        "toolbox_pages": len(data["toolboxes"]),
        "constructors_source_checked": sum(
            entry["coverage"]["constructor_source_checked"] for entry in data["python_api"]
        ),
        "constructors_with_structural_rules": sum(
            entry["coverage"]["structural_check"] for entry in data["python_api"]
        ),
        "semantic_rules_complete": sum(
            entry["coverage"]["semantic_rules_complete"] for entry in data["python_api"]
        ),
        "engine_verified": False,
        "note": "Full official inventory is catalogued; typed Scene validation covers core commands and does not imply full Python API semantic coverage.",
    }
