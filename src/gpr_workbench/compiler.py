"""Deterministic Hash input for the typed basic scene contract."""

from .models import Box, Cylinder, SceneConfig, Sphere
from .validation import check_scene, resolve_domain


SUPPORTED_HASH_COMMANDS = (
    "#title", "#domain_mode", "#domain", "#dx_dy_dz", "#time_step_stability_factor",
    "#time_window", "#omp_threads", "#pml_cells", "#material", "#waveform",
    "#box", "#sphere", "#cylinder", "#hertzian_dipole", "#magnetic_dipole",
    "#rx", "#src_steps", "#rx_steps", "#geometry_view",
)


def number(value) -> str:
    # Hash parser distinguishes integer time-window counts from physical floats.
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


def point(values) -> str:
    return " ".join(number(value) for value in values)


def compile_scene(raw) -> str:
    report = check_scene(raw)
    if not report.valid:
        raise ValueError("Scene validation failed: " + "; ".join(
            f"{issue.path}: {issue.message}" for issue in report.issues if issue.severity == "error"
        ))
    scene = SceneConfig.model_validate(report.normalized_scene)
    if scene.advanced_objects:
        raise ValueError("Advanced API objects are registered for structural checks only; .in compilation is not yet implemented.")
    if scene.execution.study or scene.execution.subgrid:
        raise ValueError("Official Study and Subgrid modes require a dedicated Python Scene compiler, which is not yet implemented.")
    if scene.random_seed is not None:
        # A metadata seed must never be presented as having seeded an engine object.
        seed_note = f"## workbench metadata seed: {scene.random_seed}; basic scene has no stochastic objects\n"
    else:
        seed_note = ""
    lines = [f"#title: {scene.display_name}"]
    if scene.domain.mode is not None:
        lines.append(f"#domain_mode: {scene.domain.mode}")
    lines += [
        f"#domain: {point(scene.domain.size)}",
        f"#dx_dy_dz: {point(scene.grid.spacing)}",
        f"#time_step_stability_factor: {number(scene.grid.time_step_factor)}",
        f"#time_window: {number(scene.time_window.time if scene.time_window.time is not None else scene.time_window.iterations)}",
    ]
    if scene.execution.omp_threads is not None:
        lines.append(f"#omp_threads: {scene.execution.omp_threads}")
    if scene.pml_cells is not None:
        lines.append(f"#pml_cells: {point(scene.pml_cells)}")
    for material in scene.materials:
        lines.append(f"#material: {point((material.er, material.se, material.mr, material.sm))} {material.id}")
    for waveform in scene.waveforms:
        lines.append(f"#waveform: {waveform.wave_type} {number(waveform.amp)} {number(waveform.freq)} {waveform.id}")
    for geometry in scene.geometry:
        if isinstance(geometry, Box):
            params = f"{point(geometry.p1)} {point(geometry.p2)}"
        elif isinstance(geometry, Sphere):
            params = f"{point(geometry.center)} {number(geometry.radius)}"
        elif isinstance(geometry, Cylinder):
            params = f"{point(geometry.p1)} {point(geometry.p2)} {number(geometry.radius)}"
        else:
            raise ValueError(f"Unsupported geometry primitive: {type(geometry).__name__}")
        averaging = f" {geometry.averaging}" if geometry.averaging is not None else ""
        lines.append(f"#{geometry.kind}: {params} {geometry.material_id}{averaging}")
    for source in scene.sources:
        params = f"{source.polarisation} {point(source.position)} {source.waveform_id}"
        if source.stop is not None:
            params += f" {number(source.start if source.start is not None else 0.0)} {number(source.stop)}"
        elif source.start is not None:
            params += f" {number(source.start)}"
        lines.append(f"#{source.kind}: {params}")
    # Anonymous Rx with explicit outputs need a stable generated engine ID in Hash syntax.
    explicit_ids = {receiver.id for receiver in scene.receivers if receiver.id is not None}
    for index, receiver in enumerate(scene.receivers, 1):
        params = point(receiver.position)
        receiver_id = receiver.id
        if receiver_id is None and receiver.outputs is not None:
            receiver_id = f"wb_rx_{index}"
            while receiver_id in explicit_ids:
                receiver_id += "_"
            explicit_ids.add(receiver_id)
        if receiver_id is not None:
            params += f" {receiver_id}"
        if receiver.outputs is not None:
            if not receiver.outputs:
                raise ValueError("Empty receiver output list cannot be mapped to #rx syntax; remove the receiver or select default/explicit components.")
            params += " " + " ".join(receiver.outputs)
        lines.append(f"#rx: {params}")
    if scene.acquisition.traces > 1:
        lines += [f"#src_steps: {point(scene.acquisition.source_step)}",
                  f"#rx_steps: {point(scene.acquisition.receiver_step)}"]
    if scene.outputs.geometry_view:
        extents, _, _, _ = resolve_domain(scene)
        lines.append(
            f"#geometry_view: 0 0 0 {point(extents)} {point(scene.grid.spacing)} "
            f"{scene.outputs.geometry_view_filename} {scene.outputs.geometry_view_type}"
        )
    return seed_note + "\n".join(lines) + "\n"


def execution_manifest(raw) -> dict:
    """Parameters that belong to gprMax.run rather than the .in file."""
    report = check_scene(raw)
    if not report.valid:
        raise ValueError("Scene validation failed; cannot build execution manifest.")
    scene = SceneConfig.model_validate(report.normalized_scene)
    config = scene.execution
    kwargs = {
        "n": scene.acquisition.traces,
        "cpu_precision": config.precision,
        "gpu_precision": config.precision,
        "geometry_only": config.geometry_only,
        "geometry_fixed": False,
        "taskfarm": config.taskfarm,
        "mpi": list(config.mpi) if config.mpi is not None else None,
    }
    if config.backend != "cpu":
        kwargs[{"cuda": "gpu", "opencl": "opencl", "metal": "metal"}[config.backend]] = (
            config.device_ids if config.device_ids is not None else True
        )
    return {"engine_version": scene.engine_version, "run_kwargs": kwargs,
            "engine_verified": False, "note": "Prepared for isolated worker execution; solver has not been started."}
