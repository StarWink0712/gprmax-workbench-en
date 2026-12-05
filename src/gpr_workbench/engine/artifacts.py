"""Manage engine outputs without touching inputs, configuration, or logs."""

import re
from pathlib import Path

from .results import BSCAN_NAME, TRACE_NAME, TRASH_NAME


SNAPSHOT_DIRECTORY = re.compile(r"model\d*_snaps")
FIELD_SUFFIXES = {".h5", ".vtkhdf", ".vti", ".vts", ".vtu", ".vtp", ".vtk"}


def _kind(relative):
    if len(relative.parts) == 1:
        if relative.name == BSCAN_NAME:
            return "merged_bscan"
        if TRACE_NAME.fullmatch(relative.name):
            return "single_trace"
        if relative.suffix.lower() in FIELD_SUFFIXES - {".h5"}:
            return "geometry_view"
    if (len(relative.parts) == 2 and SNAPSHOT_DIRECTORY.fullmatch(relative.parts[0])
            and relative.suffix.lower() in FIELD_SUFFIXES):
        return "field_snapshot"
    return None


def _candidate(root, relative):
    path = root / relative
    if root.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Symbolic links outside the attempt directory cannot be modified.")
    return path


def list_outputs(directory, *, trash=False):
    root = Path(directory) / TRASH_NAME if trash else Path(directory)
    if not root.is_dir() or root.is_symlink():
        return []
    rows = []
    for item in root.iterdir():
        if item.is_symlink():
            continue
        paths = item.iterdir() if item.is_dir() and SNAPSHOT_DIRECTORY.fullmatch(item.name) else (item,)
        for path in paths:
            relative = path.relative_to(root)
            if (kind := _kind(relative)) and path.is_file() and not path.is_symlink():
                rows.append(dict(name=relative.as_posix(), kind=kind, size=path.stat().st_size))
    return sorted(rows, key=lambda row: (row["kind"], tuple(
        (int(part), "") if part.isdecimal() else (-1, part)
        for part in re.split(r"(\d+)", row["name"]))))


def change_output(directory, name, action):
    if action not in {"trash", "restore", "purge", "delete"}:
        raise ValueError("Unknown file operation.")
    relative = Path(name)
    if (relative.anchor or ".." in relative.parts or relative.as_posix() != name or not _kind(relative)):
        raise ValueError("File is not a managed simulation output artifact.")
    directory = Path(directory)
    trash = directory / TRASH_NAME
    if action == "delete":
        target = _candidate(directory, relative)
        if not target.is_file():
            raise ValueError("File no longer exists.")
        target.unlink()
        return True
    source_root, destination_root = (directory, trash) if action == "trash" else (trash, directory)
    source = _candidate(source_root, relative)
    if not source.is_file():
        raise ValueError("File no longer exists.")
    if action == "purge":
        source.unlink()
        return True
    destination = _candidate(destination_root, relative)
    if destination.exists():
        raise ValueError("A file with the same name already exists at the destination.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)
    return True


def purge_all_outputs(directory) -> int:
    """Permanently delete all active and trashed solver output files in one attempt directory."""
    directory = Path(directory)
    removed = 0
    for item in list_outputs(directory, trash=False):
        change_output(directory, item["name"], "trash")
    for item in list_outputs(directory, trash=True):
        change_output(directory, item["name"], "purge")
        removed += 1
    return removed


def storage_summary(directory) -> dict:
    active = list_outputs(directory, trash=False)
    trashed = list_outputs(directory, trash=True)
    return {
        "active_count": len(active),
        "trash_count": len(trashed),
        "bytes": sum(row["size"] for row in active) + sum(row["size"] for row in trashed),
    }
