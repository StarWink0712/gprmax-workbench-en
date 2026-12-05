import json
import re
from importlib.resources import files
from pathlib import Path

from gpr_workbench.engine.environment import inspect_environment, resolve_data_directory
from gpr_workbench.store import ExperimentStore
from gpr_workbench.ui.services import WorkbenchServices


def test_default_workspace_ignores_unrelated_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("GPR_WORKBENCH_EN_DATA", raising=False)
    other_directory = tmp_path / "other-workspace"
    monkeypatch.setenv("GPR_WORKBENCH_DATA", str(other_directory))
    services = WorkbenchServices()
    expected = tmp_path / ".gpr-workbench-en"
    assert services.data_directory == expected
    assert inspect_environment()["data_directory"] == str(expected)
    assert services.models.service == f"gpr-workbench:{expected}"
    assert services.agent_config.vault == services.models.service
    assert not other_directory.exists()


def test_explicit_directory_overrides_environment(tmp_path, monkeypatch):
    configured = tmp_path / "configured"
    explicit = tmp_path / "explicit"
    monkeypatch.setenv("GPR_WORKBENCH_EN_DATA", str(configured))
    assert resolve_data_directory() == configured
    assert WorkbenchServices().data_directory == configured
    assert resolve_data_directory(explicit) == explicit
    assert WorkbenchServices(explicit).data_directory == explicit
    assert inspect_environment(explicit)["data_directory"] == str(explicit)


def test_bundled_text_language():
    package = Path(str(files("gpr_workbench")))
    han = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
    offenders = [str(path.relative_to(package)) for path in package.rglob("*")
                 if path.suffix in {".py", ".json", ".md", ".css"}
                 and han.search(path.read_text("utf-8"))]
    assert not offenders, f"Unexpected bundled text language: {offenders}"
    example = json.loads(package.joinpath("data/example_scene.json").read_text("utf-8"))
    assert "Buried" in example["display_name"]


def test_workspace_preserves_user_supplied_unicode(tmp_path):
    name = "\u4e2d\u6587\u6a21\u578b / Caf\u00e9"
    with ExperimentStore(tmp_path / "workbench.sqlite3") as store:
        model = store.create_model(name)
        assert store.get(model["id"])["display_name"] == name
