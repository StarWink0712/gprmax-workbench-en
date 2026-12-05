"""Geometry and physical-scale checks for the interactive 3D preview."""

import json
from copy import deepcopy
from types import SimpleNamespace

import numpy as np

from gpr_workbench.compiler import compile_scene
from gpr_workbench.ui.scene_geometry import (
    XY_CAMERA, camera_basis, collapsed_axes, cylinder_mesh, normalize_camera,
    sphere_mesh, scene_figure, scene_figure_2d,
)
from gpr_workbench.ui.state import WorkbenchState, initial_scene


def test_equal_world_scale_shared_tick_interval_and_rx_above_soil():
    raw = initial_scene()
    figure = scene_figure(raw)
    view = figure["layout"]["scene"]
    assert view["aspectmode"] == "data"
    assert view["dragmode"] == "orbit"
    assert view["camera"]["projection"]["type"] == "orthographic"
    assert view["camera"]["up"] == {"x": 0, "y": 1, "z": 0}
    assert [view[f"{axis}axis"]["range"] for axis in "xyz"] == [[0, 600], [0, 500], [0, 300]]
    assert {view[f"{axis}axis"]["dtick"] for axis in "xyz"} == {100}
    receiver = next(trace for trace in figure["data"] if trace.get("meta", {}).get("role") == "Rx")
    soil = next(trace for trace in figure["data"] if trace.get("meta", {}).get("object_id") == "soil")
    assert receiver["x"] == [120]
    assert receiver["y"] == [420]
    assert receiver["z"] == [0]
    assert min(receiver["y"]) - max(soil["y"]) == 20
    assert receiver["textposition"] == ["top right"]
    source = next(trace for trace in figure["data"] if trace.get("meta", {}).get("role") == "Tx")
    assert source["textposition"] == ["top left"]
    json.dumps(figure, allow_nan=False)


def test_infinite_display_window_does_not_change_simulation_configuration():
    raw = initial_scene()
    before = deepcopy(raw)
    content = compile_scene(raw)
    figure = scene_figure(raw, span_mm=240)
    target = next(trace for trace in figure["data"] if trace.get("meta", {}).get("object_id") == "pipe")
    assert figure["layout"]["meta"]["extents_mm"] == [600, 500, 240]
    assert min(target["z"]) == 0 and max(target["z"]) == 240
    assert np.isclose(np.ptp(target["x"]), 60) and np.isclose(np.ptp(target["y"]), 60)
    assert raw == before and compile_scene(raw) == content
    assert raw["domain"]["size"][2] == "inf" and raw["domain"]["mode"] == "TM"


def test_finite_3d_extents_and_markers_use_real_coordinates():
    raw = initial_scene()
    raw["domain"] = {"size": ["600 mm", "500 mm", "200 mm"], "mode": "3D"}
    raw["geometry"][0]["p1"][2], raw["geometry"][0]["p2"][2] = 0, "200 mm"
    for obj in raw["sources"] + raw["receivers"]:
        obj["position"][2] = "100 mm"
    figure = scene_figure(raw, span_mm=900)
    assert figure["layout"]["meta"]["extents_mm"] == [600, 500, 200]
    assert figure["layout"]["meta"]["infinite_axis"] is None
    receiver = next(trace for trace in figure["data"] if trace.get("meta", {}).get("role") == "Rx")
    assert receiver["z"] == [100]


def test_tilted_cylinder_preserves_its_radius_and_axis_endpoints():
    start, end = np.array([10, 20, 30]), np.array([80, 100, 110])
    vertices, triangles = cylinder_mesh(start, end, 7)
    axis = (end - start).astype(float)
    direction = axis / np.linalg.norm(axis)
    offsets = np.asarray(vertices[:-2]) - start
    projection = offsets @ direction
    distance = np.linalg.norm(offsets - projection[:, None] * direction, axis=1)
    assert np.allclose(distance, 7)
    assert np.allclose(projection[:48], 0) and np.allclose(projection[48:], np.linalg.norm(axis))
    assert np.allclose(vertices[-2], start) and np.allclose(vertices[-1], end)
    assert len(triangles) == 192


def test_sphere_vertices_have_one_physical_radius():
    center = np.array([40, 50, 60])
    vertices, triangles = sphere_mesh(center, 12)
    assert np.allclose(np.linalg.norm(np.asarray(vertices) - center, axis=1), 12)
    assert all(0 <= index < len(vertices) for triangle in triangles for index in triangle)


def test_geometry_edit_updates_mesh_without_changing_camera():
    raw = initial_scene()
    camera = {"eye": {"x": 2, "y": 1, "z": 3}, "projection": {"type": "perspective"}}
    before = deepcopy(camera)
    first = scene_figure(raw, camera=camera)
    raw["geometry"][1]["radius"] = "50 mm"
    second = scene_figure(raw, camera=camera)
    target = next(trace for trace in second["data"] if trace.get("meta", {}).get("object_id") == "pipe")
    assert np.isclose(np.ptp(target["x"]), 100)
    assert first["layout"]["scene"]["camera"] == second["layout"]["scene"]["camera"]
    assert camera == before


def test_invalid_parameter_produces_an_empty_view():
    raw = initial_scene()
    raw["grid"]["spacing"][0] = "invalid"
    figure = scene_figure(raw)
    assert figure["data"] == []
    assert figure["layout"]["annotations"][0]["text"] == "Invalid parameter format"


def mock_preview():
    from gpr_workbench.ui.scene_preview import ScenePreview
    calls = []
    view = ScenePreview.__new__(ScenePreview)
    view.ctx, view.selected = SimpleNamespace(state=WorkbenchState()), None
    view._signature = view.signature(view.figure())
    view.chart = SimpleNamespace(run_plot_method=lambda *args: calls.append(args),
                                 update_figure=lambda figure: calls.append(("figure", figure)),
                                 props=lambda *args: None)
    return view, calls


def test_native_camera_rotation_preserves_valid_up_without_a_relayout_loop():
    view, calls = mock_preview()
    camera = {"eye": {"x": 1, "y": 1, "z": 2}, "up": {"x": 0, "y": 0, "z": 1}}
    view.camera_changed(SimpleNamespace(args={"camera": camera}))
    assert view.ctx.state.preview_camera["up"] == camera["up"]
    assert view.ctx.state.preview_camera["projection"]["type"] == "orthographic"
    assert camera["up"]["z"] == 1
    first_count = len(calls)
    view.camera_changed(SimpleNamespace(args={"camera": view.ctx.state.preview_camera}))
    assert len(calls) == first_count


def test_plotly_native_camera_payload_and_partial_camera_events_are_preserved():
    view, _ = mock_preview()
    camera = {"eye": {"x": 2, "y": 1, "z": 3}, "up": {"x": 0, "y": 1, "z": 0}}
    view.camera_changed(SimpleNamespace(args={"scene.camera": camera}))
    assert view.ctx.state.preview_camera["eye"] == camera["eye"]
    view.camera_changed(SimpleNamespace(args={"scene.camera.eye.x": 4}))
    assert view.ctx.state.preview_camera["eye"] == {"x": 4, "y": 1, "z": 3}


def test_xy_front_hides_collapsed_z_and_restores_ticks_on_rotation():
    raw = initial_scene()
    figure = scene_figure(raw, camera=XY_CAMERA)
    axes = figure["layout"]["scene"]
    assert axes["xaxis"]["visible"] and axes["yaxis"]["visible"]
    assert not axes["zaxis"]["visible"]
    assert axes["xaxis"]["dtick"] == axes["yaxis"]["dtick"] == 100
    tx, rx = axes["annotations"]
    assert (tx["x"], tx["y"], tx["z"]) == (100, 420, 0)
    assert (rx["x"], rx["y"], rx["z"]) == (120, 420, 0)
    assert tx["yshift"] == rx["yshift"] == 16
    assert scene_figure(raw)["layout"]["scene"]["zaxis"]["visible"]
    view, calls = mock_preview()
    view.camera_changed(SimpleNamespace(args={"scene.camera": XY_CAMERA}))
    assert len(calls) == 1 and calls[0][0] == "figure"
    view.camera_changed(SimpleNamespace(args={"scene.camera": XY_CAMERA}))
    assert len(calls) == 1


def test_degenerate_up_is_repaired_for_all_axis_aligned_cameras():
    for index, axis in enumerate("xyz"):
        eye = dict.fromkeys("xyz", 0)
        eye[axis] = 2
        camera = {"eye": eye, "up": eye}
        before = deepcopy(camera)
        repaired = normalize_camera(camera)
        direction, right, up = camera_basis(repaired)
        assert np.isclose(np.linalg.norm(right), 1) and np.isclose(np.linalg.norm(up), 1)
        assert np.isclose(np.dot(up, direction), 0)
        assert collapsed_axes(repaired) == (axis,)
        assert camera == before


def test_antennas_reverse_label_sides_in_rear_view_without_moving():
    raw = initial_scene()
    front = scene_figure(raw, camera=XY_CAMERA)
    rear_camera = deepcopy(XY_CAMERA)
    rear_camera["eye"]["z"] = -2
    rear = scene_figure(raw, camera=rear_camera)
    for role, front_position, rear_position in [
        ("Tx", "top left", "top right"), ("Rx", "top right", "top left")
    ]:
        a, b = [next(t for t in figure["data"] if t.get("meta", {}).get("role") == role)
                for figure in (front, rear)]
        assert a["textposition"] == [front_position] and b["textposition"] == [rear_position]
        assert all(a[axis] == b[axis] for axis in "xyz")


def test_planar_projection_preserves_pipe_circle_scale_and_antenna_positions():
    raw = initial_scene()
    before, content = deepcopy(raw), compile_scene(raw)
    figure = scene_figure_2d(raw, "pipe")
    layout = figure["layout"]
    assert "scene" not in layout
    assert layout["yaxis"]["scaleanchor"] == "x" and layout["yaxis"]["scaleratio"] == 1
    assert layout["xaxis"]["range"] == [0, 600] and layout["yaxis"]["range"] == [0, 500]
    pipe = next(t for t in figure["data"] if t.get("meta", {}).get("object_id") == "pipe")
    assert np.isclose(np.ptp(pipe["x"]), 60) and np.isclose(np.ptp(pipe["y"]), 60)
    assert np.allclose(np.hypot(np.array(pipe["x"]) - 300, np.array(pipe["y"]) - 200), 30)
    receiver = next(t for t in figure["data"] if t.get("meta", {}).get("role") == "Rx")
    assert receiver["x"] == [120] and receiver["y"] == [420]
    assert receiver["customdata"] == [[120, 420, 0]]
    assert raw == before and compile_scene(raw) == content
    json.dumps(figure, allow_nan=False)


def test_planar_projection_follows_invariant_axis_for_yz_and_xz_models():
    for invariant, expected in [(0, ["y", "z"]), (1, ["x", "z"])]:
        raw = initial_scene()
        def swap(values):
            values[invariant], values[2] = values[2], values[invariant]
        swap(raw["domain"]["size"])
        for obj in raw["geometry"]:
            swap(obj["p1"])
            swap(obj["p2"])
        for obj in raw["sources"] + raw["receivers"]:
            swap(obj["position"])
        figure = scene_figure_2d(raw)
        assert figure["layout"]["meta"]["view_axes"] == expected
        pipe = next(t for t in figure["data"] if t.get("meta", {}).get("object_id") == "pipe")
        assert np.isclose(np.ptp(pipe["x"]), 60) and np.isclose(np.ptp(pipe["y"]), 60)


def test_view_mode_switch_keeps_3d_camera_and_simulation_draft():
    view, calls = mock_preview()
    state = view.ctx.state
    state.preview_camera = normalize_camera(XY_CAMERA)
    before, content, version = deepcopy(state.scene), compile_scene(state.scene), state.version
    state.preview_mode = "2d"
    assert "scene" not in view.figure()["layout"]
    view.camera_changed(SimpleNamespace(args={"scene.camera": {"eye": {"z": -2}}}))
    assert state.preview_camera == normalize_camera(XY_CAMERA)
    view.reset()
    assert calls[-1][0] == "relayout" and calls[-1][1]["xaxis.range"] == [0, 600]
    state.preview_mode = "3d"
    assert view.figure()["layout"]["scene"]["camera"] == normalize_camera(XY_CAMERA)
    assert state.scene == before and compile_scene(state.scene) == content and state.version == version


def test_planar_invalid_parameters_return_empty_view():
    raw = initial_scene()
    raw["grid"]["spacing"][0] = "invalid"
    assert scene_figure_2d(raw)["data"] == []
