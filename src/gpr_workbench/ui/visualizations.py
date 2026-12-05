"""Scientific SVG views from configuration and explicitly synthetic demonstration data."""

import csv
import html
import io
import math
from functools import lru_cache

from ..models import SceneConfig
from ..validation import check_scene, resolve_domain, resolve_point
from .terms import normalize_result_labels


def scene_svg(raw: dict, selected: str | None = None, show_grid=True) -> str:
    report = check_scene(raw)
    if report.normalized_scene is None:
        return '<div class="preview-error">Cannot render scene: invalid parameter format. Check the Validation report.</div>'
    scene = SceneConfig.model_validate(report.normalized_scene)
    extents, cells, invariant, mode = resolve_domain(scene)
    axes = [i for i in range(3) if i != invariant][:2] if invariant is not None else [0, 1]
    horizontal, vertical = axes
    width, height, y0, plot_height = 760, 320, 24, 220
    if any(not math.isfinite(extents[i]) or extents[i] <= 0 for i in axes):
        return '<div class="preview-error">Model domain extents must be positive.</div>'
    y_ticks = [f"{extents[vertical] * 1000 * (1 - index / 5):.4g}" for index in range(6)]
    # Reserve distinct gutters for the Y title and the widest numeric label.
    x0 = max(96, math.ceil(max(map(len, y_ticks)) * 18 * .65) + 52)
    plot_width = width - x0 - 42
    x_divisions = 6
    if max(len(f"{extents[horizontal] * 1000 * index / 6:.4g}") for index in range(7)) * 18 * .65 > plot_width / 6 - 12:
        x_divisions = 4

    def xy(point, role="point"):
        resolved = resolve_point(point, extents, scene.grid.spacing, invariant, mode, role)
        return (
            x0 + resolved[horizontal] / extents[horizontal] * plot_width,
            y0 + (1 - resolved[vertical] / extents[vertical]) * plot_height,
        )

    def text(x, y, content, color="#425d69", size=18, anchor="start", css_class=""):
        size = max(size, 18)
        return f'<text class="{css_class}" x="{x:.2f}" y="{y:.2f}" fill="{color}" font-size="{size}" text-anchor="{anchor}">{html.escape(str(content))}</text>'

    shapes = [
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Idealized geometry preview of current scene" xmlns="http://www.w3.org/2000/svg">',
        '<defs><pattern id="scene-grid" width="32.4" height="30.4" patternUnits="userSpaceOnUse"><path d="M 32.4 0 L 0 0 0 30.4" fill="none" stroke="#cfdddf" stroke-width=".5"/></pattern>'
        '<pattern id="soil-hatch" width="12" height="12" patternUnits="userSpaceOnUse"><circle cx="2" cy="3" r=".6" fill="#98b6ac"/><circle cx="9" cy="8" r=".6" fill="#98b6ac"/></pattern>'
        f'<clipPath id="scene-clip"><rect x="{x0}" y="{y0}" width="{plot_width}" height="{plot_height}"/></clipPath></defs>',
        f'<rect x="{x0}" y="{y0}" width="{plot_width}" height="{plot_height}" fill="#f3f8fa" stroke="#c9d9dc"/>',
        '<g clip-path="url(#scene-clip)">',
    ]
    material_ids = {material.id: material for material in scene.materials}
    for geometry in scene.geometry:
        color = "#dceae1" if geometry.kind == "box" else "#c77b45"
        if geometry.material_id == "free_space":
            color = "#f3f8fa"
        stroke = "#ad6234" if geometry.id == selected else "#91aaa0" if geometry.kind == "box" else "#90613e"
        if geometry.kind == "box":
            p1 = xy(geometry.p1, "lower")
            p2 = xy(geometry.p2, "upper")
            x, y, box_width, box_height = p1[0], p2[1], p2[0] - p1[0], p1[1] - p2[1]
            if box_width > 0 and box_height > 0:
                shapes.append(f'<rect x="{x}" y="{y}" width="{box_width}" height="{box_height}" fill="{color}" stroke="{stroke}"/>')
                shapes.append(f'<rect x="{x}" y="{y}" width="{box_width}" height="{box_height}" fill="url(#soil-hatch)" opacity=".7"/>')
                material = material_ids.get(geometry.material_id)
                label = geometry.display_name or geometry.id
                if material:
                    label += f" · εr {material.er:g}"
                shapes.append(text(x + 20, y + 34, label, "#648074", 12))
        else:
            center = geometry.center if geometry.kind == "sphere" else geometry.p1
            cx, cy = xy(center)
            rx = geometry.radius / extents[horizontal] * plot_width
            ry = geometry.radius / extents[vertical] * plot_height
            if geometry.kind == "cylinder":
                start = xy(geometry.p1, "lower")
                end = xy(geometry.p2, "upper")
                if math.dist(start, end) > 1:
                    # Project the whole cylinder axis, rather than drawing only one end face.
                    shapes.append(
                        f'<line x1="{start[0]}" y1="{start[1]}" x2="{end[0]}" y2="{end[1]}" '
                        f'stroke="{color}" stroke-width="{2*min(rx,ry)}" stroke-linecap="round"/>'
                    )
                    shapes.append(text((start[0]+end[0])/2+12, (start[1]+end[1])/2-12,
                                       geometry.display_name or geometry.id, "#735b47", 12))
                    continue
            shapes.append(f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="{color}" stroke="{stroke}" stroke-width="2"/>')
            shapes.append(f'<ellipse cx="{cx}" cy="{cy}" rx="{max(rx - 5, 0)}" ry="{max(ry - 5, 0)}" fill="#f1c6a1" opacity=".65"/>')
            if geometry.id == selected:
                shapes.append(f'<rect x="{cx-rx-9}" y="{cy-ry-9}" width="{2*rx+18}" height="{2*ry+18}" rx="4" fill="none" stroke="#bc713c" stroke-dasharray="4 4"/>')
            shapes.append(text(cx + rx + 18, cy - 3, geometry.display_name or geometry.id, "#735b47", 12))
            shapes.append(text(cx + rx + 18, cy + 15, f"r = {geometry.radius * 1000:g} mm", "#977c65", 10))
    if show_grid:
        shapes.append(f'<rect x="{x0}" y="{y0}" width="{plot_width}" height="{plot_height}" fill="url(#scene-grid)" opacity=".7"/>')
    for index, source in enumerate(scene.sources):
        sx, sy = xy(source.position)
        shapes.append(f'<path d="M {sx} {sy+9} L {sx-7} {sy-5} L {sx+7} {sy-5} Z" fill="#147d72"/>')
        shapes.append(text(sx, sy - 13, "Tx" if index == 0 else f"Tx {index+1}", "#147d72", 11, "middle"))
    for index, receiver in enumerate(scene.receivers):
        rx, ry = xy(receiver.position)
        shapes.append(f'<circle cx="{rx}" cy="{ry}" r="5" fill="#fff" stroke="#4c7184" stroke-width="2"/>')
        shapes.append(text(rx, ry + 25, "Rx" if index == 0 else f"Rx {index+1}", "#4c7184", 11, "middle"))
    shapes.append("</g>")
    for index in range(x_divisions + 1):
        x = x0 + plot_width * index / x_divisions
        shapes += [f'<path d="M{x} {y0+plot_height}v5" stroke="#8a9fa4"/>',
                   text(x, y0 + plot_height + 28, f"{extents[horizontal]*1000*index/x_divisions:.4g}",
                        anchor="middle", css_class="axis-tick-x")]
    for index, label in enumerate(y_ticks):
        y = y0 + plot_height * index / 5
        shapes.append(text(x0 - 14, y + 4, label, anchor="end", css_class="axis-tick-y"))
    shapes.append(text(x0 + plot_width / 2, height - 14, f"{'XYZ'[horizontal]} / mm",
                       anchor="middle", css_class="axis-title-x"))
    shapes.append(f'<text class="axis-title-y" x="18" y="{y0+plot_height/2}" transform="rotate(-90 18 {y0+plot_height/2})" fill="#425d69" font-size="18" text-anchor="middle">{"XYZ"[vertical]} / mm</text>')
    shapes.append("</svg>")
    return "".join(shapes)


@lru_cache(maxsize=1)
def synthetic_data() -> tuple[tuple[float, ...], ...]:
    """An analytical wave illustration, not an engine output or inferred measurement."""
    data = []
    for sample in range(90):
        time = sample / 89 * 12
        row = []
        for trace in range(50):
            x = trace / 49 * 0.6
            arrival = 3.0 + math.sqrt((x - 0.3) ** 2 + 0.12 ** 2) * 19
            def pulse(offset, width):
                arg = offset / width
                return (1 - 2 * arg * arg) * math.exp(-arg * arg)
            row.append(0.65 * pulse(time - 1.9, 0.32) + 0.9 * pulse(time - arrival, 0.38))
        data.append(tuple(row))
    return tuple(data)


def processed_data(background=False, gain_db=0, dewow=False, mute_ns=0, invert=False) -> list[list[float]]:
    factor = 10 ** (gain_db / 20)
    original = synthetic_data()
    means = [sum(row[trace] for row in original) / len(original) for trace in range(50)] if dewow else [0] * 50
    output = []
    for sample, original_row in enumerate(original):
        row = [value - means[trace] for trace, value in enumerate(original_row)]
        mean = sum(row) / len(row) if background else 0
        sign = -1 if invert else 1
        muted = sample / 89 * 12 < mute_ns
        output.append([0 if muted else (value - mean) * factor * sign for value in row])
    return output


def bscan_svg(background=False, gain_db=0, trace=25, **processing) -> str:
    rows = processed_data(background, gain_db, **processing)
    x0, y0, plot_width, plot_height = 54, 24, 590, 320
    result = ['<svg viewBox="0 0 670 395" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Synthetic B-scan demo (analytical, not gprMax output)">']
    result.append(f'<rect x="{x0}" y="{y0}" width="{plot_width}" height="{plot_height}" fill="#fff"/>')
    for sample, row in enumerate(rows):
        for column, value in enumerate(row):
            # Clip to a fixed display range so gain controls visibly change contrast.
            shade = int(245 - min(max((value + 1) / 2, 0), 1) * 210)
            result.append(
                f'<rect x="{x0+column*plot_width/50:.1f}" y="{y0+sample*plot_height/90:.1f}" '
                f'width="{plot_width/50+.2:.1f}" height="{plot_height/90+.2:.1f}" fill="rgb({shade},{shade},{shade})"/>'
            )
    result.append(f'<line x1="{x0+trace*plot_width/50}" y1="{y0}" x2="{x0+trace*plot_width/50}" y2="{y0+plot_height}" stroke="#2ead9c" stroke-width="1.5" stroke-dasharray="5 4"/>')
    for index in range(7):
        result.append(f'<text x="{x0+index*plot_width/6}" y="368" fill="#607278" font-size="11" text-anchor="middle">{index*100}</text>')
        result.append(f'<text x="41" y="{y0+index*plot_height/6+4}" fill="#607278" font-size="11" text-anchor="end">{index*2}</text>')
    result.append('<text x="350" y="392" fill="#607278" font-size="11" text-anchor="middle">Position (mm)</text><text x="14" y="185" transform="rotate(-90 14 185)" fill="#607278" font-size="11" text-anchor="middle">Time (ns)</text></svg>')
    return "".join(result)


def ascan_svg(background=False, gain_db=0, trace=25, **processing) -> str:
    rows = processed_data(background, gain_db, **processing)
    values = [row[min(max(trace, 0), 49)] for row in rows]
    scale = max(max(abs(value) for value in values), 1)
    points = " ".join(f"{45+i/89*285:.2f},{155-value/scale*105:.2f}" for i, value in enumerate(values))
    return (
        '<svg viewBox="0 0 360 330" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Synthetic A-scan demo">'
        '<rect x="45" y="28" width="285" height="254" fill="#f7fafa" stroke="#dce5e5"/>'
        '<path d="M45 155H330 M45 92H330 M45 218H330" stroke="#dae5e4" stroke-dasharray="3 5"/>'
        f'<polyline points="{points}" fill="none" stroke="#147d72" stroke-width="2"/>'
        '<text x="45" y="303" fill="#607278" font-size="11">0</text><text x="318" y="303" fill="#607278" font-size="11">12</text>'
        '<text x="190" y="326" fill="#607278" font-size="11" text-anchor="middle">Time (ns)</text>'
        '<text x="12" y="155" transform="rotate(-90 12 155)" fill="#607278" font-size="11" text-anchor="middle">Amplitude [a.u.]</text></svg>'
    )


def data_csv(background=False, gain_db=0, **processing) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["synthetic_demo_time_ns"] + [f"trace_{index+1}_arbitrary_amplitude" for index in range(50)])
    for sample, row in enumerate(processed_data(background, gain_db, **processing)):
        writer.writerow([sample / 89 * 12] + row)
    return buffer.getvalue().encode("utf-8-sig")


def signal_figure(kind="b", trace=25, result=None, *, dark=False, colormap="grayscale", **processing):
    """Declarative Plotly figure; browser bundle ships with NiceGUI."""
    if result is None:
        result = {"data": synthetic_data(), "times_ns": [i / 89 * 12 for i in range(90)],
                  "x": [i / 49 * 600 for i in range(50)], "x_label": "Position (mm)",
                  "component": "Amplitude", "unit": "a.u.", "synthetic": True}
    else:
        result = normalize_result_labels(result)
    from ..engine.results import processed_matrix
    matrix = processed_matrix(result, **processing)
    data, times, x = matrix.tolist(), result["times_ns"], result["x"]
    trace = max(0, min(trace, len(x) - 1))
    peak = max(float(abs(matrix).max()), 1e-15)
    unit = result["unit"]
    time_end = times[-1]
    xr = [min(x), max(x)] if min(x) != max(x) else [x[0] - .5, x[0] + .5]
    paper = "#18212f" if dark else "#ffffff"
    plot_bg = "#121316" if dark else "#fafafa"
    ink = "#d4d4d8" if dark else "#262626"
    grid = "#27292e" if dark else "#e5e5e5"
    zero = "#52525b" if dark else "#a3a3a3"
    cursor_color = "#f59e0b" if dark else "#c2410c"
    wave_color = "#f4f4f5" if dark else "#18181b"
    layout = {"autosize": True, "font": {"family": "IBM Plex Sans, Avenir Next, Segoe UI, sans-serif", "size": 12, "color": ink},
              "paper_bgcolor": paper, "plot_bgcolor": plot_bg,
              "margin": {"l": 60, "r": 16, "t": 14, "b": 46},
              "uirevision": str(result.get("files", "synthetic-demo")) + result["component"], "dragmode": "zoom",
              "hoverlabel": {"bgcolor": "#1f2024", "font": {"size": 12, "color": "#f4f4f5"}}}
    config = {"displaylogo": False, "responsive": True, "scrollZoom": True, "displayModeBar": True,
              "modeBarButtonsToRemove": ["lasso2d", "select2d"],
              "toImageButtonOptions": {"format": "png", "filename": ("synthetic-demo-" if result["synthetic"] else "gprmax-")
                                       + kind + "scan", "scale": 2}}
    if kind == "b":
        if colormap == "seismic":
            scale = (
                [[0, "#60a5fa"], [.26, "#2563eb"], [.5, "#121316"], [.74, "#dc2626"], [1, "#f87171"]]
                if dark else
                [[0, "#1e40af"], [.26, "#93c5fd"], [.5, "#f8fafc"], [.74, "#fca5a5"], [1, "#b91c1c"]]
            )
        else:
            # Pure neutral grayscale with exact mid-gray zero so zero-amplitude background has zero color cast.
            scale = [[0, "#ffffff"], [.5, "#808080"], [1, "#0a0a0a"]]
        layout.update({"xaxis": {"title": {"text": result["x_label"]}, "range": xr, "gridcolor": grid, "linecolor": grid},
                       "yaxis": {"title": {"text": "Time (ns)"}, "range": [time_end, times[0]], "gridcolor": grid, "linecolor": grid},
                       "shapes": [{"type": "line", "x0": x[trace], "x1": x[trace],
                                   "y0": times[0], "y1": time_end, "line": {"color": cursor_color, "dash": "dot", "width": 1.6}}]})
        series = {"type": "heatmap", "x": x, "y": times, "z": data,
                  "customdata": [[index + 1 for index in range(len(x))] for _ in times],
                  "zmin": -1 if result["synthetic"] else -peak,
                  "zmax": 1 if result["synthetic"] else peak, "showscale": False, "zsmooth": False,
                  "colorscale": scale,
                  "hovertemplate": "Trace %{customdata}<br>" + result["x_label"] +
                                   ": %{x:.3f}<br>Time: %{y:.3f} ns<br>Amplitude: %{z:.6g} " + unit + "<extra></extra>"}
    else:
        layout.update({"xaxis": {"title": {"text": "Time (ns)"}, "range": [times[0], time_end], "gridcolor": grid, "linecolor": grid},
                       "yaxis": {"title": {"text": f"{result['component']} [{unit}]"},
                                 "gridcolor": grid, "zerolinecolor": zero, "linecolor": grid}})
        series = {"type": "scatter", "mode": "lines", "x": times, "y": [row[trace] for row in data],
                  "line": {"color": wave_color, "width": 1.75},
                  "hovertemplate": f"Trace {trace + 1}<br>Time: %{{x:.3f}} ns<br>Amplitude: %{{y:.6g}} {unit}<extra></extra>"}
    return {"data": [series], "layout": layout, "config": config}
