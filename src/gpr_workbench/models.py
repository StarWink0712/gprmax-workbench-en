"""Versioned scene contract shared by manual editing, Agent tools and workers."""

import re
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator

from .units import (
    Conductivity, Coordinate, Extent, Finite, Frequency, Length, MagneticLoss,
    PositiveLength, PositiveTime, Time,
)


def normalize_name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Name must be a string.")
    value = unicodedata.normalize("NFC", value).strip()
    if not value or len(value) > 160:
        raise ValueError("Name must contain 1 to 160 characters.")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("Name cannot contain control or invisible formatting characters.")
    return value


def validate_token(value: str) -> str:
    if not value or re.search(r"[\s:#]", value) or any(
        unicodedata.category(char).startswith("C") for char in value
    ):
        raise ValueError("Identifier must be non-empty and cannot contain whitespace, ':', '#', or control characters.")
    return value


DisplayName = Annotated[str, StringConstraints(min_length=1, max_length=160)]
Token = Annotated[str, StringConstraints(min_length=1)]
Point = tuple[Coordinate, Coordinate, Coordinate]
Step = tuple[Length, Length, Length]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
Component = Literal["Ex", "Ey", "Ez", "Hx", "Hy", "Hz", "Ix", "Iy", "Iz"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True, allow_inf_nan=False)


class Domain(Contract):
    size: tuple[Extent, Extent, Extent] = Field(
        title="Domain Size", description="Three-axis SI extents; use 'inf' for the invariant axis in 2D models",
    )
    mode: Literal["3D", "TM", "TE"] | None = Field(
        default=None, title="Domain Mode", description="Leave unset to let gprMax infer the mode",
    )


class Grid(Contract):
    spacing: tuple[PositiveLength, PositiveLength, PositiveLength] = Field(title="Grid Spacing")
    time_step_factor: Annotated[Finite, Field(gt=0, le=1)] = Field(default=1, title="CFL Time-Step Stability Factor")


class TimeWindow(Contract):
    time: PositiveTime | None = Field(
        default=None, title="Simulated Time Window", description="Physical duration in seconds (distinct from wall-clock runtime)",
    )
    iterations: PositiveInt | None = Field(
        default=None, title="Iterations", description="Number of FDTD iterations; superseded when 'time' is set",
    )


class Material(Contract):
    id: Token = Field(title="Material ID")
    er: Annotated[Finite, Field(ge=1)] = Field(title="Relative Permittivity")
    se: Conductivity = Field(title="Conductivity")
    mr: Annotated[Finite, Field(ge=1)] = Field(title="Relative Permeability")
    sm: MagneticLoss = Field(title="Magnetic Loss")
    display_name: str | None = Field(default=None, title="Material Name")
    provenance: str | None = Field(
        default=None, title="Constitutive Provenance",
        description="Literature citation, lab measurement, or explicit modeling assumption",
    )

    @field_validator("id")
    @classmethod
    def material_id(cls, value):
        validate_token(value)
        if "+" in value:
            raise ValueError("Character '+' is reserved in gprMax material IDs; use '_' instead.")
        return value

    @field_validator("se", "sm")
    @classmethod
    def loss_nonnegative(cls, value):
        if isinstance(value, float) and value < 0:
            raise ValueError("Loss parameters must be non-negative.")
        return value


class Waveform(Contract):
    id: Token = Field(title="Waveform ID")
    wave_type: Literal[
        "gaussian", "gauspulse", "gaussiandot", "gaussiandotnorm", "gaussiandotdot",
        "gaussiandotdotnorm", "ricker", "gaussianprime", "gaussiandoubleprime",
        "sine", "contsine", "impulse",
    ] = Field(title="Waveform Type", description="Built-in gprMax excitation waveform ('user' waveforms belong to advanced API)")
    amp: Finite = Field(title="Amplitude Scaling", description="Physical scaling depends on source type; not implicitly normalized")
    freq: Frequency = Field(title="Center Frequency")

    @field_validator("id")
    @classmethod
    def waveform_id(cls, value):
        return validate_token(value)


class Source(Contract):
    kind: Literal["hertzian_dipole", "magnetic_dipole"] = Field(title="Point Source Type")
    position: Point = Field(title="Source Position")
    polarisation: Literal["x", "y", "z"] = Field(title="Polarization Axis")
    waveform_id: Token = Field(title="Waveform ID")
    start: Annotated[Time, Field(ge=0)] | None = Field(default=None, title="Start Delay")
    stop: Annotated[Time, Field(ge=0)] | None = Field(default=None, title="Removal Time")

    @field_validator("waveform_id")
    @classmethod
    def reference_id(cls, value):
        return validate_token(value)


class Receiver(Contract):
    position: Point = Field(title="Receiver Position")
    id: Token | None = Field(default=None, title="Receiver ID")
    outputs: list[Component] | None = Field(
        default=None, title="Output Components", description="Leave unset to record gprMax default field components",
    )

    @field_validator("id")
    @classmethod
    def receiver_id(cls, value):
        return validate_token(value) if value is not None else value


class GeometryBase(Contract):
    id: Token = Field(title="Object ID", description="Workbench identifier for inspector paths and sweeps; not emitted to .in")
    display_name: str | None = Field(default=None, title="Object Name")
    material_id: Token = Field(title="Material ID")
    averaging: Literal["y", "n"] | None = Field(
        default=None, title="Dielectric Smoothing", description="Leave unset to use gprMax default smoothing",
    )

    @field_validator("id", "material_id")
    @classmethod
    def object_token(cls, value):
        return validate_token(value)


class Box(GeometryBase):
    kind: Literal["box"] = "box"
    p1: Point = Field(title="Lower Corner (p1)")
    p2: Point = Field(title="Upper Corner (p2)")


class Sphere(GeometryBase):
    kind: Literal["sphere"] = "sphere"
    center: Point = Field(title="Center")
    radius: PositiveLength = Field(title="Radius")


class Cylinder(GeometryBase):
    kind: Literal["cylinder"] = "cylinder"
    p1: Point = Field(
        title="First Face Center (p1)",
        description="Center coordinates of the first circular end face defining the cylinder axis.",
    )
    p2: Point = Field(
        title="Second Face Center (p2)",
        description="Center coordinates of the opposite circular end face defining axis orientation and length.",
    )
    radius: PositiveLength = Field(title="Radius")


Geometry = Annotated[Box | Sphere | Cylinder, Field(discriminator="kind")]


class Acquisition(Contract):
    traces: PositiveInt = Field(default=1, title="Number of Traces")
    merge_bscan: bool = Field(default=False, strict=True, title="Merge B-scan (bscan.out)")
    source_step: Step = Field(default=(0, 0, 0), title="Source Step per Trace")
    receiver_step: Step = Field(default=(0, 0, 0), title="Receiver Step per Trace")


class OutputConfig(Contract):
    geometry_view: bool = Field(default=False, strict=True, title="Export Geometry View (#geometry_view)")
    geometry_view_type: Literal["n", "f"] = Field(
        default="n", title="Geometry Mesh Type", description="'n' for per-cell voxel mesh, 'f' for per-cell-edge fine mesh",
    )
    geometry_view_filename: Token = Field(default="geometry", title="Geometry Filename Prefix")

    @field_validator("geometry_view_filename")
    @classmethod
    def valid_filename(cls, value):
        validate_token(value)
        if "/" in value or "\\" in value or ".." in value:
            raise ValueError("Geometry filename prefix cannot contain path separators or '..'.")
        return value


class ExecutionConfig(Contract):
    backend: Literal["cpu", "cuda", "opencl", "metal"] = Field(default="cpu", title="Compute Backend")
    precision: Literal["single", "double"] = Field(default="single", title="Floating-Point Precision")
    device_ids: list[Annotated[int, Field(strict=True, ge=0)]] | None = Field(default=None, title="GPU Device IDs")
    omp_threads: PositiveInt | None = Field(default=None, title="OpenMP Threads")
    subgrid: bool = Field(default=False, strict=True, title="Huygens Subgridding (HSG)")
    study: bool = Field(default=False, strict=True, title="Official Study Mode")
    mpi: tuple[PositiveInt, PositiveInt, PositiveInt] | None = Field(default=None, title="MPI Domain Decomposition")
    taskfarm: bool = Field(default=False, strict=True, title="MPI task farm")
    geometry_only: bool = Field(default=False, strict=True, title="Geometry Only")


class AdvancedObject(Contract):
    api_id: str = Field(title="Official Python API ID")
    parameters: dict[str, JsonValue] = Field(default_factory=dict, title="API Parameters")
    # Generic advanced fields do not silently become fully supported input.


class SceneConfig(Contract):
    schema_version: Literal["1.0"] = "1.0"
    engine_version: Literal["4.0.2"] = "4.0.2"
    display_name: DisplayName = Field(title="Model Name")
    domain: Domain
    grid: Grid
    time_window: TimeWindow
    materials: list[Material] = Field(default_factory=list, title="Materials")
    waveforms: list[Waveform] = Field(default_factory=list, title="Waveforms")
    sources: list[Source] = Field(default_factory=list, title="Sources")
    receivers: list[Receiver] = Field(default_factory=list, title="Receivers")
    geometry: list[Geometry] = Field(default_factory=list, title="Geometry Objects", description="Evaluated in declaration order")
    pml_cells: tuple[
        Annotated[int, Field(strict=True, ge=0)], Annotated[int, Field(strict=True, ge=0)],
        Annotated[int, Field(strict=True, ge=0)], Annotated[int, Field(strict=True, ge=0)],
        Annotated[int, Field(strict=True, ge=0)], Annotated[int, Field(strict=True, ge=0)],
    ] | None = Field(
        default=None, title="PML Thickness (Cells)",
        description="(x0, y0, z0, xmax, ymax, zmax); leave unset to use gprMax defaults",
    )
    acquisition: Acquisition = Field(default_factory=Acquisition)
    outputs: OutputConfig = Field(default_factory=OutputConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    result_intent: Literal["fields", "a_scan", "b_scan", "geometry"] = Field(default="fields", title="Result Intent")
    advanced_objects: list[AdvancedObject] = Field(default_factory=list, title="Advanced API Objects")
    random_seed: Annotated[int, Field(strict=True, ge=0)] | None = Field(
        default=None, title="Experiment Random Seed",
        description="Archived reproducibility seed; stochastic advanced objects must also pass explicit seeds",
    )

    @field_validator("display_name")
    @classmethod
    def scene_name(cls, value):
        return normalize_name(value)


def scene_schema() -> dict:
    schema = SceneConfig.model_json_schema()
    # Normalize constraint names emitted by annotated validators into standard JSON Schema keywords.
    def normalize_constraints(node):
        if isinstance(node, dict):
            for source, target in (("gt", "exclusiveMinimum"), ("ge", "minimum"),
                                   ("lt", "exclusiveMaximum"), ("le", "maximum")):
                if source in node:
                    node[target] = node.pop(source)
            for child in node.values():
                normalize_constraints(child)
        elif isinstance(node, list):
            for child in node:
                normalize_constraints(child)

    normalize_constraints(schema)
    schema["$id"] = "urn:gpr-workbench:scene:1.0:gprmax:4.0.2"
    schema["x-input-quantities"] = {
        "accepted": ["SI number", "number with unit string", {"value": "number", "unit": "unit"}],
        "normalized": "SI number; infinity markers remain strings",
        "note": "This JSON Schema describes SI-normalized values; unit strings and {value, unit} inputs are normalized by SceneConfig.",
    }
    return schema
