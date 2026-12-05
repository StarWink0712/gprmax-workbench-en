"""Validated review proposals with atomic, reversible draft application."""

import hashlib
import json
from copy import deepcopy
from uuid import uuid4

from ..models import Acquisition, ExecutionConfig, OutputConfig
from ..validation import check_scene


DEFAULT_SECTIONS = {
    "outputs": lambda: OutputConfig().model_dump(),
    "acquisition": lambda: Acquisition().model_dump(),
    "execution": lambda: ExecutionConfig().model_dump(),
}


def scene_hash(scene):
    return hashlib.sha256(json.dumps(scene, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def differences(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        rows = []
        for key in sorted(before.keys() | after.keys()):
            current = f"{path}.{key}" if path else key
            if key not in before or key not in after:
                rows.append(dict(path=current, before=before.get(key), after=after.get(key)))
            else:
                rows.extend(differences(before[key], after[key], current))
        return rows
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [row for index, (old, new) in enumerate(zip(before, after))
                for row in differences(old, new, f"{path}.{index}")]
    return [] if before == after else [dict(path=path, before=before, after=after)]


def patched(scene, changes):
    candidate = deepcopy(scene)
    for change in changes:
        parts = change["path"].split(".")
        if not parts or any(not part or part.startswith("_") for part in parts):
            raise ValueError("Invalid field path.")
        target = candidate
        try:
            for depth, part in enumerate(parts[:-1]):
                if isinstance(target, list):
                    index = int(part)
                    if not 0 <= index < len(target):
                        raise ValueError("List index out of range.")
                    target = target[index]
                else:
                    if depth == 0 and part not in target and part in DEFAULT_SECTIONS:
                        target[part] = DEFAULT_SECTIONS[part]()
                    target = target[part]
            key = int(parts[-1]) if isinstance(target, list) else parts[-1]
            if isinstance(key, int) and not 0 <= key < len(target):
                raise ValueError("List index out of range.")
            target[key] = deepcopy(change["value"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError(f"Field does not exist or cannot be assigned: {change['path']}") from exc
    return candidate


def validate_candidate(candidate):
    report = check_scene(candidate)
    if not report.valid:
        raise ValueError("; ".join(f"{issue.path}: {issue.message}" for issue in report.issues
                                 if issue.severity == "error")[:4000])
    return report


def propose(state, audit, conversation_id, run_id, candidate, explanation):
    report = validate_candidate(candidate)
    changes = differences(state.scene, candidate)
    if not changes:
        raise ValueError("No parameter changes detected.")
    for material in candidate.get("materials", []):
        prior = next((m for m in state.scene.get("materials", []) if m["id"] == material["id"]), None)
        if prior != material and not material.get("provenance", "").strip():
            raise ValueError(f"Material '{material['id']}' must include non-empty provenance stating its source or unverified assumption.")
    row = dict(id=uuid4().hex, conversation_id=conversation_id, run_id=run_id,
               draft_id=state.draft_id, base_version=state.version, base_hash=scene_hash(state.scene),
               scene=candidate, changes=changes, explanation=explanation)
    audit.add_proposal(row)
    return dict(proposal_id=row["id"], status="pending_review", base_version=state.version,
                changes=changes, explanation=explanation,
                warnings=[dict(path=i.path, message=i.message) for i in report.issues if i.severity == "warning"])


def apply(state, audit, identifier):
    row = audit.proposal(identifier)
    if row["status"] != "pending":
        raise ValueError("This proposal has already been reviewed.")
    if (row["draft_id"] != state.draft_id or row["base_version"] != state.version
            or row["base_hash"] != scene_hash(state.scene)):
        raise ValueError("Draft has changed since this proposal was created; ask the Agent for a fresh proposal.")
    validate_candidate(row["scene"])
    audit.transition(identifier, "applied")
    state.remember()
    state.scene = deepcopy(row["scene"])
    state.version += 1
    state.dirty = True
    state.agent_changes = row["changes"]
    state.agent_proposal_id = identifier
    state.batch_candidates.clear()
    state.selection = ("domain", None)
    return row
