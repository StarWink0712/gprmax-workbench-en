"""Physical-coordinate scene views, independent of the UI and solver."""

import math
from copy import deepcopy

import numpy as np

from ..models import SceneConfig
from ..validation import check_scene, resolve_domain, resolve_point


DEFAULT_CAMERA = {
    "eye": {"x": 1.45, "y": .9, "z": 1.55},
    "up": {"x": 0, "y": 1, "z": 0},
    "center": {"x": 0, "y": 0, "z": 0},
    "projection": {"type": "orthographic"},
}
XY_CAMERA = {
    "eye": {"x": 0, "y": 0, "z": 2},
    "up": {"x": 0, "y": 1, "z": 0},
    "center": {"x": 0, "y": 0, "z": 0},
    "projection": {"type": "orthographic"},
}
BOX_TRIANGLES = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
                 (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                 (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
BOX_EDGES = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
             (0, 4), (1, 5), (2, 6), (3, 7)]


def infinite_axis(raw):
    try:
        sizes = raw["domain"]["size"]
        axes = [axis for axis, value in enumerate(sizes) if value == "inf"]
        return axes[0] if len(axes) == 1 else None
    except (KeyError, TypeError):
        return None


def box_vertices(lower, upper):
    x0, y0, z0 = lower
    x1, y1, z1 = upper
    return [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]


def cylinder_mesh(start, end, radius, segments=48):
    start, end = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    axis = end - start
    length = np.linalg.norm(axis)
    if length <= 1e-12:
        return [], []
    direction = axis / length
    helper = np.eye(3)[int(np.argmin(np.abs(direction)))]
    basis_u = np.cross(direction, helper)
    basis_u /= np.linalg.norm(basis_u)
    basis_v = np.cross(direction, basis_u)
    ring = [radius * (math.cos(angle) * basis_u + math.sin(angle) * basis_v)
            for angle in np.linspace(0, 2 * math.pi, segments, endpoint=False)]
    vertices = [(start + offset).tolist() for offset in ring]
    vertices += [(end + offset).tolist() for offset in ring]
    vertices += [start.tolist(), end.tolist()]
    triangles = []
    for index in range(segments):
        following = (index + 1) % segments
        triangles += [(index, following, index + segments),
                      (following, following + segments, index + segments),
                      (segments * 2, following, index),
                      (segments * 2 + 1, index + segments, following + segments)]
    return vertices, triangles


def sphere_mesh(center, radius, rings=18, segments=36):
    center = np.asarray(center, dtype=float)
    vertices = [center + [0, radius, 0]]
    for latitude in range(1, rings):
        phi = math.pi * latitude / rings
        for longitude in range(segments):
            theta = 2 * math.pi * longitude / segments
            vertices.append(center + radius * np.array([
                math.sin(phi) * math.cos(theta), math.cos(phi), math.sin(phi) * math.sin(theta)]))
    vertices.append(center + [0, -radius, 0])
    triangles = []
    for index in range(segments):
        triangles.append((0, 1 + index, 1 + (index + 1) % segments))
    for latitude in range(rings - 2):
        first = 1 + latitude * segments
        for index in range(segments):
            following = (index + 1) % segments
            triangles += [(first + index, first + following, first + segments + index),
                          (first + following, first + segments + following, first + segments + index)]
    final = len(vertices) - 1
    last_ring = 1 + (rings - 2) * segments
    for index in range(segments):
        triangles.append((final, last_ring + (index + 1) % segments, last_ring + index))
    return [vertex.tolist() for vertex in vertices], triangles


def mesh_trace(vertices, triangles, name, color, opacity, identifier):
    return dict(type="mesh3d", name=name, x=[p[0] for p in vertices], y=[p[1] for p in vertices],
                z=[p[2] for p in vertices], i=[t[0] for t in triangles],
                j=[t[1] for t in triangles], k=[t[2] for t in triangles],
                color=color, opacity=opacity, flatshading=False, showlegend=False,
                meta={"object_id": identifier},
                hovertemplate=name + "<br>X %{x:.1f} mm<br>Y %{y:.1f} mm<br>Z %{z:.1f} mm<extra></extra>",
                lighting=dict(ambient=.8, diffuse=.6, specular=.18, roughness=.85))


def edge_trace(vertices, edges, color, width=1.5):
    points = []
    for start, end in edges:
        points.extend([vertices[start], vertices[end], (None, None, None)])
    return dict(type="scatter3d", mode="lines",
                x=[p[0] for p in points], y=[p[1] for p in points], z=[p[2] for p in points],
                line=dict(color=color, width=width), showlegend=False, hoverinfo="skip")


def tick_step(length):
    target = length / 6
    power = 10 ** math.floor(math.log10(target))
    return next(multiplier * power for multiplier in (1, 2, 2.5, 5, 10)
                if multiplier * power >= target)


def normalize_camera(camera=None):
    """Preserve valid rotations, repairing only undefined camera directions."""
    result = deepcopy(DEFAULT_CAMERA)
    for key in ("eye", "center", "up"):
        if isinstance((camera or {}).get(key), dict):
            result[key].update(camera[key])
    eye, center, up = [np.array([result[key][axis] for axis in "xyz"], dtype=float)
                       for key in ("eye", "center", "up")]
    if not np.all(np.isfinite(eye - center)) or np.linalg.norm(eye - center) < 1e-8:
        eye = center + np.array([0., 0., 2.])
        result["eye"] = dict(zip("xyz", eye.tolist()))
    direction = (eye - center) / np.linalg.norm(eye - center)
    if (not np.all(np.isfinite(up)) or np.linalg.norm(up) < 1e-8
            or np.linalg.norm(np.cross(direction, up)) / np.linalg.norm(up) < .01):
        up = np.array([0., 1., 0.])
        if abs(np.dot(direction, up)) > .95:
            up = np.array([0., 0., 1.])
        up -= direction * np.dot(up, direction)
        up /= np.linalg.norm(up)
        result["up"] = dict(zip("xyz", up.tolist()))
    result["projection"] = {"type": "orthographic"}
    return result


def camera_basis(camera):
    camera = normalize_camera(camera)
    direction = np.array([camera["eye"][axis] - camera["center"][axis] for axis in "xyz"], dtype=float)
    direction /= np.linalg.norm(direction)
    right = np.cross([camera["up"][axis] for axis in "xyz"], direction)
    right /= np.linalg.norm(right)
    return direction, right, np.cross(direction, right)


def collapsed_axes(camera):
    direction, _, _ = camera_basis(camera)
    return tuple("xyz"[index] for index, value in enumerate(direction) if abs(value) >= .97)


def antenna_text_positions(positions, right, up):
    """Move labels in screen space; antenna coordinates always stay unchanged."""
    projected = np.asarray(positions) @ np.asarray([right, up]).T
    result = ["top right"] * len(positions)
    if len(positions) < 2:
        return result
    for index, position in enumerate(projected):
        distances = np.linalg.norm(projected - position, axis=1)
        distances[index] = np.inf
        nearest = int(np.argmin(distances))
        delta = position - projected[nearest]
        if distances[nearest] <= 80:
            if abs(delta[0]) > 1e-6:
                result[index] = "top left" if delta[0] < 0 else "top right"
            else:
                result[index] = "bottom left" if (delta[1] < 0 or
                                                  (delta[1] == 0 and index < nearest)) else "top right"
    return result


def scene_figure(raw, selected=None, *, span_mm=300, camera=None, revision="scene", dark=False):
    """A clipped window of declared infinite axes, with unmodified SI parameters."""
    paper = "#0d121a" if dark else "#ffffff"
    background = "#131b26" if dark else "#f3f6fa"
    ink, grid = ("#cbd5e1", "#243144") if dark else ("#334155", "#d8e1ec")
    selection = "#5ea0ff" if dark else "#1d56c9"
    config = dict(displaylogo=False, responsive=True, scrollZoom=True, displayModeBar=False)
    layout = dict(autosize=True, paper_bgcolor=paper, margin=dict(l=10, r=10, t=16, b=28),
                  font=dict(family="IBM Plex Sans, Avenir Next, Segoe UI, sans-serif", size=12, color=ink),
                  uirevision=revision, hoverlabel=dict(bgcolor="#162030", font=dict(color="#f1f5f9", size=12)))
    report = check_scene(raw)
    if report.normalized_scene is None:
        layout["annotations"] = [dict(text="Invalid parameter format", x=.5, y=.5, xref="paper", yref="paper", showarrow=False)]
        return dict(data=[], layout=layout, config=config)
    scene = SceneConfig.model_validate(report.normalized_scene)
    extents, _, invariant, mode = resolve_domain(scene)
    clipped = infinite_axis(raw)
    if clipped is not None:
        if not math.isfinite(span_mm) or span_mm <= 0:
            raise ValueError("Display span must be positive")
        extents[clipped] = span_mm / 1000
    if any(not math.isfinite(value) or value <= 0 for value in extents):
        layout["annotations"] = [dict(text="Invalid model domain size", x=.5, y=.5, xref="paper", yref="paper", showarrow=False)]
        return dict(data=[], layout=layout, config=config)
    mm = [value * 1000 for value in extents]
    interval = tick_step(max(mm))
    camera = normalize_camera(camera)
    hidden_axes = collapsed_axes(camera)
    axes = {
        f"{'xyz'[axis]}axis": dict(title=dict(text=f"{'XYZ'[axis]} / mm", font=dict(size=14)),
                                  range=[0, mm[axis]], tickmode="linear", tick0=0, dtick=interval,
                                  tickfont=dict(size=12), showbackground=True, backgroundcolor=background,
                                  gridcolor=grid, zerolinecolor=grid, showspikes=False,
                                  visible="xyz"[axis] not in hidden_axes)
        for axis in range(3)
    }
    if not hidden_axes:
        # Leave the shared X/Z corner clear in the 3D view. The axis range is unchanged.
        axes["zaxis"].update(tickmode="array", tickvals=[
            index * interval for index in range(math.ceil(mm[2] / interval))
        ])
    layout["scene"] = dict(**axes, aspectmode="data", camera=camera, dragmode="orbit")
    layout["meta"] = dict(extents_mm=mm, infinite_axis=clipped, invariant_axis=invariant,
                          equal_world_scale=True)
    def point(values, role="point"):
        return [value * 1000 for value in resolve_point(values, extents, scene.grid.spacing, invariant, mode, role)]
    data = []
    domain = box_vertices([0, 0, 0], mm)
    data.append(edge_trace(domain, BOX_EDGES, "#475872" if dark else "#94a3b8", 1.2))
    palette = ["#5ba890", "#c99a5b", "#6f8fb8", "#a882a6"]
    target_default = "#e0824d" if dark else "#c86d3b"
    material_colors = {material.id: palette[index % len(palette)] for index, material in enumerate(scene.materials)}
    for obj in scene.geometry:
        name = obj.display_name or obj.id
        color = material_colors.get(obj.material_id, target_default)
        active = obj.id == selected
        if obj.kind == "box":
            vertices = box_vertices(point(obj.p1, "lower"), point(obj.p2, "upper"))
            color = ("#253549" if dark else "#dce8f5") if obj.material_id == "free_space" else color
            data.append(mesh_trace(vertices, BOX_TRIANGLES, name, color, .28 if dark else .30, obj.id))
            data.append(edge_trace(vertices, BOX_EDGES, selection if active else ("#4e7a6d" if dark else "#6f9688"),
                                   3 if active else 1.4))
        else:
            if obj.kind == "sphere":
                vertices, triangles = sphere_mesh(point(obj.center), obj.radius * 1000)
            else:
                vertices, triangles = cylinder_mesh(point(obj.p1, "lower"), point(obj.p2, "upper"), obj.radius * 1000)
            if vertices:
                data.append(mesh_trace(vertices, triangles, name, color, .96, obj.id))
                if active and obj.kind == "cylinder":
                    count = (len(vertices) - 2) // 2
                    edges = [(index, (index + 1) % count) for index in range(count)]
                    edges += [(index + count, (index + 1) % count + count) for index in range(count)]
                    edges += [(index, index + count) for index in range(0, count, count // 4)]
                    data.append(edge_trace(vertices, edges, selection, 3))
    all_positions = [point(obj.position) for obj in [*scene.sources, *scene.receivers]]
    _, right, up = camera_basis(camera)
    label_positions = antenna_text_positions(all_positions, right, up) if all_positions else []
    offset = 0
    layout["scene"]["annotations"] = []
    for kind, objects, color, symbol in [
        ("Tx", scene.sources, "#38d9c0" if dark else "#0d7a6f", "diamond"),
        ("Rx", scene.receivers, "#68a2ff" if dark else "#1d56c9", "circle"),
    ]:
        if not objects:
            continue
        positions = [point(obj.position) for obj in objects]
        labels = [kind if len(objects) == 1 else f"{kind} {index+1}" for index in range(len(objects))]
        data.append(dict(type="scatter3d", name=kind, mode="markers",
                         x=[p[0] for p in positions], y=[p[1] for p in positions], z=[p[2] for p in positions],
                         text=labels, textposition=label_positions[offset:offset + len(objects)],
                         textfont=dict(size=14, color=color),
                         marker=dict(size=5, color=color, symbol=symbol, line=dict(color=paper, width=1.5)),
                         showlegend=False, meta={"role": kind},
                         hovertemplate="%{text}<br>X %{x:.1f} mm<br>Y %{y:.1f} mm<br>Z %{z:.1f} mm<extra></extra>"))
        for position, label, placement in zip(positions, labels, label_positions[offset:offset + len(objects)]):
            left, bottom = "left" in placement, "bottom" in placement
            layout["scene"]["annotations"].append(dict(
                x=position[0], y=position[1], z=position[2], text=label, showarrow=False,
                xanchor="right" if left else "left", yanchor="top" if bottom else "bottom",
                xshift=-9 if left else 9, yshift=-16 if bottom else 16,
                font=dict(size=14, color=color)))
        offset += len(objects)
    return dict(data=data, layout=layout, config=config)


def convex_hull(points):
    """Projected box/cylinder silhouettes, including arbitrary cylinder axes."""
    points = sorted(set(tuple(point) for point in points))
    if len(points) < 3:
        return points
    def cross(origin, a, b):
        return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])
    def half(values):
        result = []
        for point in values:
            while len(result) >= 2 and cross(result[-2], result[-1], point) <= 0:
                result.pop()
            result.append(point)
        return result[:-1]
    return half(points) + half(reversed(points))


def scene_figure_2d(raw, selected=None, *, revision="scene", dark=False):
    """Orthographic planar projection with one millimetre scale on both axes."""
    source = scene_figure(raw, selected, revision=revision, dark=dark)
    layout = source["layout"]
    if not source["data"]:
        return source
    scene = layout.pop("scene")
    invariant = layout["meta"]["invariant_axis"]
    axes = [index for index in range(3) if index != invariant] if invariant is not None else [0, 1]
    horizontal, vertical = ["xyz"[index] for index in axes]
    layout["meta"]["view_axes"] = [horizontal, vertical]
    layout.update(margin=dict(l=62, r=22, t=28, b=56), plot_bgcolor=scene["xaxis"]["backgroundcolor"],
                  dragmode="pan", showlegend=False)
    for key, axis in [("xaxis", horizontal), ("yaxis", vertical)]:
        original = scene[f"{axis}axis"]
        layout[key] = dict(title=dict(text=f"{axis.upper()} / mm", standoff=12),
                           range=original["range"], tickmode="linear", tick0=0, dtick=original["dtick"],
                           gridcolor=original["gridcolor"], zeroline=False, showline=True,
                           linecolor=original["gridcolor"], constrain="domain", automargin=True)
    layout["yaxis"].update(scaleanchor="x", scaleratio=1)
    data, antennas = [], []
    for index, trace in enumerate(source["data"]):
        if trace.get("meta", {}).get("role"):
            antennas.append(trace)
            continue
        if trace["type"] != "mesh3d" and index != 0:
            continue
        points = convex_hull(zip(
            [value for value in trace[horizontal] if value is not None],
            [value for value in trace[vertical] if value is not None]))
        if not points:
            continue
        points.append(points[0])
        active = selected is not None and trace.get("meta", {}).get("object_id") == selected
        color = trace.get("color", "#8f9eb2")
        data.append(dict(type="scatter", mode="lines", name=trace.get("name", "Domain"),
                         x=[p[0] for p in points], y=[p[1] for p in points],
                         fill="toself" if index else "none",
                         hoveron="points+fills" if index else "points",
                         fillcolor=f"rgba({int(color[1:3], 16)},{int(color[3:5], 16)},"
                                   f"{int(color[5:7], 16)},{trace.get('opacity', .3)})",
                         line=dict(color=("#5ea0ff" if dark else "#1d56c9") if active else color,
                                   width=2.5 if active else 1.5),
                         meta=trace.get("meta", {}), showlegend=False,
                         hovertemplate=trace.get("name", "Domain") +
                         f"<br>{horizontal.upper()} %{{x:.1f}} mm<br>{vertical.upper()} %{{y:.1f}} mm<extra></extra>"))
    positions = [[x, y] for trace in antennas for x, y in zip(trace[horizontal], trace[vertical])]
    labels = antenna_text_positions(positions, [1, 0], [0, 1]) if positions else []
    offset = 0
    for trace in antennas:
        original = [list(p) for p in zip(trace["x"], trace["y"], trace["z"])]
        count = len(original)
        data.append(dict(type="scatter", mode="markers+text", name=trace["name"],
                         x=trace[horizontal], y=trace[vertical], customdata=original,
                         text=trace["text"], textposition=labels[offset:offset + count],
                         textfont=trace["textfont"], marker={**trace["marker"], "size": 9},
                         cliponaxis=False, showlegend=False, meta=trace["meta"],
                         hovertemplate="%{text}<br>X %{customdata[0]:.1f} mm<br>Y %{customdata[1]:.1f} mm"
                                       "<br>Z %{customdata[2]:.1f} mm<extra></extra>"))
        offset += count
    return dict(data=data, layout=layout, config=source["config"])
