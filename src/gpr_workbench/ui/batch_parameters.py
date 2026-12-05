"""Discover scan choices from actual objects and the shared scene contract."""

import math

from ..store import parameter_definition
from ..units import UNITS


GROUPS = {"domain": "Domain", "grid": "Grid", "time_window": "Time Window",
          "materials": "Materials", "waveforms": "Waveforms", "geometry": "Geometry",
          "sources": "Sources (Tx)", "receivers": "Receivers (Rx)", "acquisition": "Acquisition",
          "pml_cells": "PML"}
FIELDS = {"size": "Domain Size", "spacing": "Spacing", "p1": "Point 1 (p1)", "p2": "Point 2 (p2)",
          "center": "Center", "position": "Position", "source_step": "Tx Step",
          "receiver_step": "Rx Step", "time": "Time Window", "freq": "Center Frequency",
          "amp": "Amplitude", "er": "Permittivity (εr)", "se": "Conductivity (σ)",
          "mr": "Permeability (μr)", "sm": "Magnetic Loss (σ*)", "radius": "Radius",
          "iterations": "Iterations", "traces": "Traces", "time_step_factor": "CFL Factor"}
DEFAULT_UNITS = {"length": "mm", "time": "ns", "frequency": "MHz",
                 "conductivity": "mS/m", "magnetic_loss": "Ohm/m", "dimensionless": ""}


def scan_parameters(scene: dict) -> dict[str, dict]:
    """Return all finite numeric scientific fields supported by the contract."""
    choices = {}

    def walk(value, parts):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, parts + [key])
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, parts + [str(index)])
        elif isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            path = ".".join(parts)
            definition = parameter_definition(scene, path)
            numeric_types = {definition.get("type")} | {
                node.get("type") for node in definition.get("anyOf", [])
            }
            if not numeric_types.intersection({"number", "integer"}):
                return
            unit = definition.get("unit", "")
            dimension = next((key for key, units in UNITS.items() if unit in units), "dimensionless")
            labels = [GROUPS[parts[0]]]
            if parts[0] == "pml_cells":
                labels = ["PML", ["x0 (X min)", "y0 (Y min)", "z0 (Z min)", "xmax (X max)", "ymax (Y max)", "zmax (Z max)"][int(parts[-1])]]
            if len(parts) > 2 and parts[1].isdigit() and isinstance(scene[parts[0]], list):
                obj = scene[parts[0]][int(parts[1])]
                labels.append(obj.get("display_name") or obj.get("id") or str(int(parts[1]) + 1))
            key = parts[-2] if parts[-1].isdigit() else parts[-1]
            if parts[0] != "pml_cells":
                labels.append(FIELDS.get(key) or definition.get("title") or key)
            if parts[-1].isdigit() and parts[0] != "pml_cells":
                labels.append(("X", "Y", "Z")[int(parts[-1])] if int(parts[-1]) < 3 else parts[-1])
            choices[path] = {"label": " / ".join(labels), "unit": DEFAULT_UNITS[dimension],
                             "dimension": dimension, "integer": "integer" in numeric_types,
                             "value_si": value, "definition": definition}

    for group in GROUPS:
        if group in scene and scene[group] is not None:
            walk(scene[group], [group])
    return choices
