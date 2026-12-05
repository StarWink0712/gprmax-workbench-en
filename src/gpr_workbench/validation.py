"""Lightweight checks with field locations; official model-building remains required."""

import math
from typing import Any, Literal

from pydantic import Field, ValidationError

from .models import Box, Contract, Cylinder, SceneConfig, Sphere
from .registry import api_entry, structural_issues


DOCS = "https://docs.gprmax.com/en/latest/input_hash_cmds.html"
RELEASE = "https://github.com/gprMax/gprMax/blob/v.4.0.2/gprMax/user_objects/"
AXES = "xyz"


class Issue(Contract):
    rule_id: str
    severity: Literal["error", "warning", "info"]
    path: str
    message: str
    source_url: str


class ValidationReport(Contract):
    schema_version: str = "1.0"
    engine_version: str = "4.0.2"
    issues: list[Issue] = Field(default_factory=list)
    normalized_scene: dict[str, Any] | None = None
    engine_verified: bool = False
    environment_verified: bool = False

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def as_dict(self) -> dict:
        return {**self.model_dump(mode="json"), "valid": self.valid}


def resolve_domain(scene: SceneConfig) -> tuple[list[float], list[int], int | None, str]:
    """Static nearest-cell estimate; engine owns final Yee/rasterisation decisions."""
    spacing = scene.grid.spacing
    inf_axes = [i for i, extent in enumerate(scene.domain.size) if extent == "inf"]
    mode = scene.domain.mode or ("TM" if inf_axes else "3D")
    invariant = inf_axes[0] if len(inf_axes) == 1 else None
    extent = [
        (2 if mode == "TE" else 1) * spacing[i] if size == "inf" else float(size)
        for i, size in enumerate(scene.domain.size)
    ]
    ratios = [size / spacing[i] for i, size in enumerate(extent)]
    cells = [int(round(ratio)) if math.isfinite(ratio) else 0 for ratio in ratios]
    if not inf_axes:
        singletons = [i for i, count in enumerate(cells) if count == 1]
        if len(singletons) == 1:
            invariant, mode = singletons[0], "TM"
    return extent, cells, invariant, mode


def resolve_point(point, extent, spacing, invariant, mode, role="point"):
    result = []
    for axis, value in enumerate(point):
        if value == "-inf":
            result.append(0.0)
        elif value == "inf":
            if axis == invariant and role == "point":
                result.append(spacing[axis] if mode == "TE" else 0.0)
            elif axis == invariant and role == "lower":
                result.append(0.0)
            else:
                result.append(extent[axis])
        else:
            result.append(float(value))
    return result


def check_scene(raw: Any, platform_system: str | None = None) -> ValidationReport:
    report = ValidationReport()

    def add(rule, path, message, severity="error", source=None):
        report.issues.append(Issue(
            rule_id=rule, severity=severity, path=path, message=message,
            source_url=source or DOCS,
        ))

    try:
        # Revalidate even when callers constructed or mutated a Pydantic object.
        scene = SceneConfig.model_validate(
            raw.model_dump(mode="python") if isinstance(raw, SceneConfig) else raw
        )
    except ValidationError as exc:
        for error in exc.errors(include_url=False):
            add("schema.field", ".".join(str(part) for part in error["loc"]),
                error["msg"], source="urn:gpr-workbench:scene:1.0")
        return report

    report.normalized_scene = scene.model_dump(mode="json")
    if scene.time_window.time is None and scene.time_window.iterations is None:
        add("time.required", "time_window", "Specify at least one of physical time window or iteration count.",
            source=RELEASE + "cmds_singleuse.py#L534")
    elif scene.time_window.time is not None and scene.time_window.iterations is not None:
        add("time.precedence", "time_window", "Both time window and iterations are set; physical time window takes precedence.", "warning",
            source=RELEASE + "cmds_singleuse.py#L534")

    extents, cells, invariant, mode = resolve_domain(scene)
    inf_axes = [i for i, extent in enumerate(scene.domain.size) if extent == "inf"]
    if len(inf_axes) > 1:
        add("domain.invariant", "domain.size", "A 2D model may have at most one invariant ('inf') axis.")
    if scene.domain.mode == "3D" and inf_axes:
        add("domain.mode", "domain.mode", "Explicit 3D mode cannot include an 'inf' domain extent.")
    if scene.domain.mode in ("TM", "TE") and len(inf_axes) != 1:
        add("domain.mode", "domain.size", "Explicit TM/TE mode requires exactly one invariant ('inf') axis.")
    if len([count for count in cells if count == 1]) > 1 or (
        invariant is not None and any(count == 1 for i, count in enumerate(cells) if i != invariant)
    ):
        add("domain.ambiguous_2d", "domain.size", "Multiple axes span a single grid cell; 2D invariant axis is ambiguous.")
    for axis, count in enumerate(cells):
        if count <= 0:
            add("domain.cells", f"domain.size.{axis}", f"Axis {AXES[axis]} must span at least one positive grid cell.")
        elif scene.domain.size[axis] != "inf" and not math.isclose(
            extents[axis] / scene.grid.spacing[axis], count, rel_tol=1e-9, abs_tol=1e-9
        ):
            add("grid.quantization", f"domain.size.{axis}",
                f"Extent is not an exact multiple of grid spacing (estimated {count} cells); gprMax will quantize cells.", "warning")

    effective_pml = list(scene.pml_cells) if scene.pml_cells is not None else None
    if effective_pml is not None:
        if invariant is not None:
            if effective_pml[invariant] or effective_pml[invariant + 3]:
                add("pml.invariant", "pml_cells", "PML boundaries on the invariant axis are disabled in 2D mode.", "info")
            effective_pml[invariant] = effective_pml[invariant + 3] = 0
        for axis, count in enumerate(cells):
            if count > 0 and effective_pml[axis] + effective_pml[axis + 3] >= count:
                add("pml.extent", "pml_cells", f"Combined PML thickness on opposite {AXES[axis]} faces cannot fill or exceed the domain.",
                    source=RELEASE + "cmds_singleuse.py#L698")

    def duplicates(values, path, reserved=()):
        seen = set(reserved)
        for index, value in enumerate(values):
            if value is None:
                continue
            if value in seen:
                add("reference.duplicate", f"{path}.{index}.id", f"Identifier '{value}' is duplicated or collides with a built-in gprMax ID.")
            seen.add(value)

    duplicates([m.id for m in scene.materials], "materials", ("pec", "free_space"))
    duplicates([w.id for w in scene.waveforms], "waveforms")
    duplicates([g.id for g in scene.geometry], "geometry")
    duplicates([r.id for r in scene.receivers], "receivers")
    material_ids = {"pec", "free_space"} | {m.id for m in scene.materials}
    waveform_ids = {w.id for w in scene.waveforms}

    def point_check(point, path, role="point", step=(0, 0, 0), traces=1):
        resolved = resolve_point(point, extents, scene.grid.spacing, invariant, mode, role)
        endpoint = [value + step[axis] * (traces - 1) for axis, value in enumerate(resolved)]
        for axis, value in enumerate(resolved):
            if min(value, endpoint[axis]) < -1e-12 or max(value, endpoint[axis]) > extents[axis] + 1e-12:
                add("geometry.bounds", f"{path}.{axis}", f"Coordinate or final scan position on {AXES[axis]} exceeds the model domain.")
        return resolved

    for index, source in enumerate(scene.sources):
        path = f"sources.{index}"
        if source.waveform_id not in waveform_ids:
            add("reference.waveform", path + ".waveform_id", f"Referenced waveform '{source.waveform_id}' does not exist.")
        if invariant is not None:
            electric = source.kind == "hertzian_dipole"
            must_invariant = (mode == "TM") == electric
            if (source.polarisation == AXES[invariant]) != must_invariant:
                add("source.2d_component", path + ".polarisation",
                    f"Source polarization is not an active field component in {mode}{AXES[invariant]} mode.")
        start = source.start if source.start is not None else 0.0
        if source.stop is not None and source.stop < start:
            add("source.interval", path + ".stop", "Source removal time cannot precede start delay.")
        point_check(source.position, path + ".position", step=scene.acquisition.source_step,
                    traces=scene.acquisition.traces)

    for index, receiver in enumerate(scene.receivers):
        point_check(receiver.position, f"receivers.{index}.position",
                    step=scene.acquisition.receiver_step, traces=scene.acquisition.traces)
        if receiver.outputs is not None and len(set(receiver.outputs)) != len(receiver.outputs):
            add("receiver.duplicate_output", f"receivers.{index}.outputs", "Duplicate output field components on receiver.", "warning")
        if scene.execution.backend != "cpu" and receiver.outputs and any(
            output.startswith("I") for output in receiver.outputs
        ):
            add("receiver.gpu_current", f"receivers.{index}.outputs",
                "GPU backends do not support Ix/Iy/Iz receiver current outputs.")

    for index, geometry in enumerate(scene.geometry):
        path = f"geometry.{index}"
        if geometry.material_id not in material_ids:
            add("reference.material", path + ".material_id", f"Referenced material '{geometry.material_id}' does not exist.")
        if isinstance(geometry, Box):
            p1 = point_check(geometry.p1, path + ".p1", "lower")
            p2 = point_check(geometry.p2, path + ".p2", "upper")
            for axis in range(3):
                if p2[axis] <= p1[axis]:
                    add("geometry.box_extent", path + ".p2", "Box upper coordinates (p2) must exceed lower coordinates (p1) on every axis.")
                elif (p2[axis] - p1[axis]) < scene.grid.spacing[axis]:
                    add("geometry.small_feature", path, "Box has an extent smaller than one grid cell and may vanish during rasterization.", "warning")
        elif isinstance(geometry, Sphere):
            point_check(geometry.center, path + ".center")
            # A sphere may intentionally intersect the model boundary; engine clips the object.
            if geometry.radius < min(scene.grid.spacing):
                add("geometry.small_feature", path + ".radius", "Sphere radius is smaller than the minimum grid spacing; verify rasterization.", "warning")
        elif isinstance(geometry, Cylinder):
            p1 = point_check(geometry.p1, path + ".p1", "lower")
            p2 = point_check(geometry.p2, path + ".p2", "upper")
            if all(math.isclose(a, b, abs_tol=1e-12) for a, b in zip(p1, p2)):
                add("geometry.cylinder_axis", path + ".p2", "Cylinder face centers (p1 and p2) cannot coincide.")

    merge = scene.acquisition.merge_bscan
    if merge and (scene.acquisition.traces < 2 or scene.execution.geometry_only):
        add("result.merge_requires_traces", "acquisition.merge_bscan", "Merging bscan.out requires at least 2 traces with field output.")
    if (merge or scene.result_intent in ("a_scan", "b_scan")) and not scene.execution.geometry_only:
        if not scene.receivers or all(receiver.outputs == [] for receiver in scene.receivers):
            add("result.receiver_required", "receivers", "A-scan / B-scan output intent requires at least one receiver with active outputs.")
        if not scene.sources and not scene.advanced_objects:
            add("result.source_missing", "sources", "No excitation source configured; A-scan / B-scan may contain zero signal.", "warning")
    if scene.result_intent == "b_scan" and scene.acquisition.traces < 2:
        add("acquisition.bscan_traces", "acquisition.traces", "Spatial B-scan intent requires at least 2 traces.")
    if scene.acquisition.traces > 1 and not any(
        (*scene.acquisition.source_step, *scene.acquisition.receiver_step)
    ):
        add("acquisition.repeated_positions", "acquisition", "Multi-trace acquisition has zero source/receiver steps; traces will repeat in place.", "warning")
    if invariant is not None and (
        scene.acquisition.source_step[invariant] or scene.acquisition.receiver_step[invariant]
    ):
        add("acquisition.invariant_step", "acquisition", "Source or receiver steps cannot move along the 2D invariant axis.")

    execution = scene.execution
    if execution.subgrid and (execution.backend != "cpu" or invariant is not None):
        add("execution.subgrid", "execution.subgrid", "Subgrids (HSG) in gprMax 4.0.2 require 3D CPU execution.")
    if execution.study and (execution.mpi is not None or execution.taskfarm):
        add("execution.study_parallel", "execution.study", "Official Study mode cannot be combined with MPI or task-farm.",
            source="https://docs.gprmax.com/en/latest/studies.html")
    if execution.backend == "metal" and platform_system is not None and platform_system != "Darwin":
        add("execution.metal_platform", "execution.backend", "Apple Metal backend requires macOS.",
            source="https://docs.gprmax.com/en/latest/accelerators.html")
    if execution.backend == "cpu" and execution.device_ids is not None:
        add("execution.cpu_device", "execution.device_ids", "GPU device IDs are not applicable when compute backend is CPU.")
    if execution.device_ids is not None and (
        not execution.device_ids or len(set(execution.device_ids)) != len(execution.device_ids)
    ):
        add("execution.device_ids", "execution.device_ids", "GPU device ID list must be non-empty and contain unique non-negative integers.")

    for index, obj in enumerate(scene.advanced_objects):
        try:
            entry = api_entry(obj.api_id)
            for issue in structural_issues(obj.api_id, obj.parameters):
                add("advanced.structure", f"advanced_objects.{index}.parameters"
                    + (f".{issue['field']}" if issue["field"] else ""),
                    issue["message"], issue["severity"], entry["release_source_url"] or entry["source_url"])
        except ValueError as exc:
            add("advanced.unknown", f"advanced_objects.{index}.api_id", str(exc))
    add("validation.engine_pending", "", "Static validation does not replace gprMax rasterization and device/resource checks.", "info")
    return report
