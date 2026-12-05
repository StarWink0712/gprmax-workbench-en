"""Read gprMax 4 HDF5 fields with measured sampling and receiver positions."""

import csv
import io
import json
import re
import tempfile
import zipfile
from pathlib import Path

import h5py
import numpy as np


BSCAN_NAME = "bscan.out"
TRACE_NAME = re.compile(r"model(\d*)\.(?:h5|out)")
TRASH_NAME = ".output-trash"


def output_files(directory):
    def ordinal(path):
        return int(TRACE_NAME.fullmatch(path.name)[1] or 0)
    return sorted((path for path in Path(directory).glob("model*")
                   if TRACE_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()), key=ordinal)


def _merged_path(directory):
    path = Path(directory) / BSCAN_NAME
    return path if path.is_file() and not path.is_symlink() else None


def _channels(file, ndim):
    return {f"{receiver}/{component}": f"{group.attrs.get('Name', receiver)} · {component}"
            for receiver, group in file.get("rxs", {}).items()
            for component, dataset in group.items() if isinstance(dataset, h5py.Dataset) and dataset.ndim == ndim}


def _sampling(dataset, file):
    return (float(dataset.attrs.get("SampleInterval", file.attrs["dt"])),
            float(dataset.attrs.get("TimeSampleOffset", 0)))


def _source_positions(file):
    return [np.asarray(source.attrs["Position"], dtype=float).tolist()
            for source in file.get("srcs", {}).values() if "Position" in source.attrs]


def merge_bscan(directory):
    """Write receiver matrices as [sample, trace], preserving native timing and coordinates."""
    directory = Path(directory)
    paths = output_files(directory)
    if len(paths) < 2:
        raise ValueError("Merging B-scan requires at least 2 trace outputs.")
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".bscan-", delete=False) as pending:
        temporary = Path(pending.name)
    try:
        with h5py.File(temporary, "w") as merged:
            metadata = merged.create_group("workbench")
            positions = metadata.create_group("receiver_positions")
            sources = metadata.create_dataset("source_positions", (len(paths),), dtype=h5py.string_dtype())
            for index, path in enumerate(paths):
                with h5py.File(path) as source:
                    available = _channels(source, 1)
                    if index == 0:
                        if not available:
                            raise ValueError("No receiver channels available to merge.")
                        first = available
                        merged.attrs.update(source.attrs)
                        merged.attrs["gprMax"] = source.attrs.get("gprMax", source.attrs.get("gprMaxVersion", "4.0.2"))
                        merged.attrs["nrx"] = len({channel.split("/")[0] for channel in first})
                        merged.attrs["ntraces"] = len(paths)
                        merged.attrs["Iterations"] = len(source[f"rxs/{next(iter(first))}"])
                        for channel in first:
                            dataset = source[f"rxs/{channel}"]
                            receiver = channel.split("/")[0]
                            if receiver not in positions:
                                positions.create_dataset(receiver, (len(paths), 3), dtype=float)
                            group = merged.require_group(f"rxs/{receiver}")
                            group.attrs.update(dataset.parent.attrs)
                            target = group.create_dataset(dataset.name.rsplit("/", 1)[-1],
                                                          (len(dataset), len(paths)), dtype=dataset.dtype,
                                                          chunks=(min(len(dataset), 8192), 1))
                            target.attrs.update(dataset.attrs)
                    if available != first:
                        raise ValueError(f"Inconsistent receiver channels across traces: {path.name}")
                    sources[index] = json.dumps(_source_positions(source))
                    for receiver in positions:
                        positions[receiver][index] = source[f"rxs/{receiver}"].attrs["Position"]
                    for channel in first:
                        dataset = source[f"rxs/{channel}"]
                        target = merged[f"rxs/{channel}"]
                        interval, offset = _sampling(dataset, source)
                        if (len(dataset) != target.shape[0] or dataset.dtype != target.dtype
                                or interval <= 0 or not np.allclose((interval, offset), _sampling(target, merged),
                                                                   rtol=1e-10, atol=1e-18)):
                            raise ValueError(f"Inconsistent time sampling; cannot merge B-scan: {path.name} · {channel}")
                        values = dataset[:]
                        if not np.isfinite(values).all():
                            raise ValueError(f"Output contains non-finite values: {path.name} · {channel}")
                        target[:, index] = values
        return temporary.replace(directory / BSCAN_NAME)
    finally:
        temporary.unlink(missing_ok=True)


def channels(directory):
    if path := _merged_path(directory):
        with h5py.File(path) as file:
            return _channels(file, 2)
    paths = output_files(directory)
    if not paths:
        return {}
    with h5py.File(paths[0]) as file:
        return _channels(file, 1)


def read_result(directory, channel=None):
    choices = channels(directory)
    if not choices:
        raise ValueError("No receiver field traces found in this attempt; inspect solver logs and raw artifacts.")
    channel = channel or next(iter(choices))
    if channel not in choices:
        raise ValueError("Selected receiver channel does not exist in this output.")
    receiver, component = channel.split("/")
    if path := _merged_path(directory):
        with h5py.File(path) as file:
            dataset = file[f"rxs/{channel}"]
            interval, offset = _sampling(dataset, file)
            times = np.arange(dataset.shape[0]) * interval + offset
            metadata = file["workbench"]
            positions = metadata["receiver_positions"][receiver][:].tolist()
            sources = [json.loads(row) for row in metadata["source_positions"].asstr()[:]]
            return _result_payload(chosen=channel, choices=choices, matrix=dataset[:], times=times,
                                   positions=positions, sources=sources, paths=[path])
    arrays, positions, sources, times = [], [], [], None
    paths = output_files(directory)
    for path in paths:
        with h5py.File(path) as file:
            group = file[f"rxs/{receiver}"]
            dataset = group[component]
            values = np.asarray(dataset[:], dtype=float)
            interval, offset = _sampling(dataset, file)
            current_times = np.arange(len(values)) * interval + offset
            if not np.isfinite(values).all() or not np.isfinite(current_times).all() or interval <= 0:
                raise ValueError(f"Invalid sampling interval or non-finite values in {path.name}.")
            if times is not None and (len(times) != len(current_times) or not np.allclose(
                    times, current_times, rtol=1e-10, atol=1e-18)):
                raise ValueError("Trace time axes are inconsistent and cannot be stacked into a B-scan.")
            times = current_times
            arrays.append(values)
            positions.append(np.asarray(group.attrs["Position"], dtype=float).tolist())
            sources.append(_source_positions(file))
    return _result_payload(chosen=channel, choices=choices, matrix=np.column_stack(arrays), times=times,
                           positions=positions, sources=sources, paths=paths)


def _result_payload(*, chosen, choices, matrix, times, positions, sources, paths):
    component = chosen.split("/")[1]
    coordinates = np.asarray(positions)
    spread = np.ptp(coordinates, axis=0)
    axis = int(np.argmax(spread))
    spatial = len(positions) > 1 and spread[axis] > 1e-12
    # Do not invent a spatial line for repeated acquisitions at one receiver.
    x = (coordinates[:, axis] * 1000).tolist() if spatial else list(range(1, len(positions) + 1))
    return {"data": matrix.tolist(), "times_ns": (times * 1e9).tolist(), "x": x,
            "x_label": f"Rx {'XYZ'[axis]} (mm)" if spatial else "Trace number",
            "positions_m": positions, "sources_m": sources, "channel": chosen,
            "channels": choices, "component": component,
            "unit": "V/m" if component in {"Ex", "Ey", "Ez"} else
                    "A/m" if component in {"Hx", "Hy", "Hz"} else
                    "A" if component in {"Ix", "Iy", "Iz"} else "engine output units",
            "files": [str(path) for path in paths], "synthetic": False}


def processed_matrix(result, background=False, gain_db=0, dewow=False, mute_ns=0, invert=False):
    matrix = np.array(result["data"], dtype=float, copy=True)
    if dewow:
        matrix -= matrix.mean(axis=0, keepdims=True)
    if background:
        matrix -= matrix.mean(axis=1, keepdims=True)
    matrix *= (-1 if invert else 1) * 10 ** (gain_db / 20)
    matrix[np.asarray(result["times_ns"]) < mute_ns] = 0
    return matrix


def result_csv(result, **options):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["time_ns"] + [f"trace_{i+1}_{result['component']}_{result['unit']}"
                                   for i in range(len(result["x"]))])
    for time, row in zip(result["times_ns"], processed_matrix(result, **options)):
        writer.writerow([time, *row])
    return buffer.getvalue().encode("utf-8-sig")


def experiment_archive(directory):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in Path(directory).rglob("*"):
            relative = path.relative_to(directory)
            if TRASH_NAME not in relative.parts and path.is_file() and not path.is_symlink():
                archive.write(path, relative)
    return buffer.getvalue()


def processed_archive(result, options):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("processed.csv", result_csv(result, **options))
        archive.writestr("processing.json", json.dumps({
            "source_files": result["files"], "channel": result["channel"], "steps": options,
            "positions_m": result["positions_m"], "sources_m": result["sources_m"],
            "order": ["dewow", "background", "gain_db", "invert", "mute_ns"],
        }, ensure_ascii=False, indent=2))
    return buffer.getvalue()
