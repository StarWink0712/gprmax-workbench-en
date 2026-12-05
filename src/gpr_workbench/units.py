"""Dimension-aware SI normalization; special infinity values stay JSON strings."""

import math
import re
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field


UNITS = {
    "length": {"m": 1, "cm": 1e-2, "mm": 1e-3, "um": 1e-6, "µm": 1e-6, "μm": 1e-6},
    "time": {"s": 1, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ns": 1e-9, "ps": 1e-12},
    "frequency": {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9},
    "conductivity": {"S/m": 1, "mS/m": 1e-3, "uS/m": 1e-6, "µS/m": 1e-6},
    "magnetic_loss": {"Ohm/m": 1, "Ω/m": 1},
    "dimensionless": {"": 1, "1": 1},
}
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"

DISPLAY_SCALES = {
    "length": (("m", 1.0), ("mm", 1e-3), ("um", 1e-6)),
    "time": (("s", 1.0), ("ms", 1e-3), ("us", 1e-6), ("ns", 1e-9), ("ps", 1e-12)),
    "frequency": (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3), ("Hz", 1.0)),
    "conductivity": (("S/m", 1.0), ("mS/m", 1e-3), ("uS/m", 1e-6)),
    "magnetic_loss": (("Ohm/m", 1.0),),
}

UNIT_PRESETS = {
    "length": ("mm", "cm", "m", "um"),
    "time": ("ns", "us", "ms", "s", "ps"),
    "frequency": ("MHz", "GHz", "kHz", "Hz"),
    "conductivity": ("mS/m", "S/m", "uS/m"),
    "magnetic_loss": ("Ohm/m",),
}


def format_quantity(value: Any, dimension: str) -> str:
    """Format raw SI floats or scientific-notation strings into readable engineering units."""
    if value is None:
        return ""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped.lower() in {"inf", "-inf"}:
            return stripped
        match = re.fullmatch(rf"({NUMBER})\s*([^\s]*)", stripped)
        if not match:
            return stripped
        num_str, unit = match.groups()
        if unit:
            try:
                num = float(num_str)
                if math.isfinite(num):
                    clean = f"{round(num, 6):g}"
                    return f"{clean} {unit}"
            except ValueError:
                return stripped
            return stripped
        try:
            value = float(num_str)
        except ValueError:
            return stripped
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return str(value)
    if value == 0:
        default_unit = {"length": "mm", "time": "ns", "frequency": "MHz",
                        "conductivity": "S/m", "magnetic_loss": "Ohm/m"}.get(dimension, "")
        return f"0 {default_unit}".strip() if dimension in {"time", "frequency"} else "0"
    choices = DISPLAY_SCALES.get(dimension)
    if not choices:
        return f"{round(float(value), 6):g}"
    abs_val = abs(float(value))
    chosen_unit, chosen_scale = choices[-1]
    for unit, scale in choices:
        if abs_val >= scale * 0.999999:
            chosen_unit, chosen_scale = unit, scale
            break
    # Prefer mm for sub-meter GPR dimensions (e.g. 0.6 m -> 600 mm, 0.002 m -> 2 mm).
    if dimension == "length" and abs_val < 1.0 and abs_val >= 1e-3 * 0.999999:
        chosen_unit, chosen_scale = "mm", 1e-3
    scaled = float(value) / chosen_scale
    # Snap tiny float representation noise such as 12.0002 -> 12 when within 0.01% or keep clean 5 sig figs.
    nearest = round(scaled, 3)
    if abs(scaled - round(scaled)) <= max(abs(scaled) * 5e-5, 1e-9):
        text = f"{int(round(scaled))}"
    elif abs(scaled - nearest) <= abs(scaled) * 5e-5:
        text = f"{nearest:g}"
    else:
        text = f"{scaled:.5g}"
    return f"{text} {chosen_unit}".strip()


def split_quantity(value: Any, dimension: str, default_unit: str | None = None) -> tuple[str, str]:
    """Split a raw SI float or unit string into (clean_number_text, unit_key) for preset dropdowns."""
    presets = UNIT_PRESETS.get(dimension, ("",))
    fallback_unit = default_unit if default_unit in presets else presets[0]
    if value is None or value == "":
        return "", fallback_unit
    if isinstance(value, str):
        stripped = value.strip()
        low = stripped.lower()
        if low in {"inf", "-inf"}:
            return low, "inf" if low == "inf" else fallback_unit
        match = re.fullmatch(rf"({NUMBER})\s*([^\s]*)", stripped)
        if match:
            num_str, unit = match.groups()
            norm_unit = {"µm": "um", "μm": "um", "µs": "us", "μs": "us",
                         "µS/m": "uS/m", "Ω/m": "Ohm/m"}.get(unit, unit)
            if norm_unit in presets:
                try:
                    num = float(num_str)
                    if math.isfinite(num):
                        return f"{round(num, 6):g}", norm_unit
                except ValueError:
                    pass
                return num_str, norm_unit
    formatted = format_quantity(value, dimension)
    parts = formatted.split(" ", 1)
    if len(parts) == 2 and parts[1] in presets:
        return parts[0], parts[1]
    return formatted, fallback_unit


def to_si(value: Any, dimension: str, markers: tuple[str, ...] = ()) -> float | str:
    if isinstance(value, str) and value.strip().lower() in markers:
        return value.strip().lower()
    if isinstance(value, bool):
        raise ValueError("Boolean values are not valid physical quantities.")
    unit = ""
    if isinstance(value, dict):
        if set(value) != {"value", "unit"}:
            raise ValueError("Physical quantity objects must contain only 'value' and 'unit'.")
        unit = value["unit"]
        value = value["value"]
    elif isinstance(value, str):
        match = re.fullmatch(rf"\s*({NUMBER})\s*([^\s]*)\s*", value)
        if not match:
            raise ValueError("Enter a finite number or a physical quantity with unit (e.g. 2 mm).")
        value, unit = match.groups()
    if not isinstance(unit, str):
        raise ValueError("Unit must be a string.")
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("Invalid numeric value for physical quantity.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid numeric value for physical quantity.") from exc
    if not math.isfinite(number):
        raise ValueError("Non-finite values may only use the string 'inf' where permitted.")
    scales = UNITS[dimension]
    if unit == "":
        scale = 1
    elif unit in scales:
        scale = scales[unit]
    else:
        raise ValueError(f"Unit {unit!r} is not valid for {dimension}; supported units: {', '.join(scales)}.")
    result = number * scale
    if not math.isfinite(result):
        raise ValueError("Unit conversion overflow.")
    return result


def quantity(dimension: str):
    return BeforeValidator(lambda value: to_si(value, dimension))


Length = Annotated[float, quantity("length"), Field(allow_inf_nan=False, json_schema_extra={"unit": "m"})]
PositiveLength = Annotated[Length, Field(gt=0)]
Time = Annotated[float, quantity("time"), Field(allow_inf_nan=False, json_schema_extra={"unit": "s"})]
PositiveTime = Annotated[Time, Field(gt=0)]
Frequency = Annotated[
    float, quantity("frequency"), Field(gt=0, allow_inf_nan=False, json_schema_extra={"unit": "Hz"})
]
Finite = Annotated[float, quantity("dimensionless"), Field(allow_inf_nan=False)]
Conductivity = Annotated[
    float | Literal["inf"],
    BeforeValidator(lambda value: to_si(value, "conductivity", ("inf",))),
    Field(json_schema_extra={"unit": "S/m"}),
]
MagneticLoss = Annotated[
    float | Literal["inf"],
    BeforeValidator(lambda value: to_si(value, "magnetic_loss", ("inf",))),
    Field(json_schema_extra={"unit": "Ohm/m"}),
]
Coordinate = Annotated[
    float | Literal["inf", "-inf"],
    BeforeValidator(lambda value: to_si(value, "length", ("inf", "-inf"))),
    Field(json_schema_extra={"unit": "m"}),
]
Extent = Annotated[
    float | Literal["inf"],
    BeforeValidator(lambda value: to_si(value, "length", ("inf",))),
    Field(json_schema_extra={"unit": "m"}),
]
