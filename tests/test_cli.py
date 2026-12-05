import json
import os
import subprocess
import sys

from gpr_workbench.cli import main


def test_cli_check_error_exit_and_compile_files(tmp_path, scene, capsys):
    input_file = tmp_path / "scene.json"
    input_file.write_text(json.dumps(scene), "utf-8")
    assert main(["check", str(input_file)]) == 0
    assert json.loads(capsys.readouterr().out)["valid"]
    output_file = tmp_path / "model.in"
    assert main(["compile", str(input_file), "--output", str(output_file)]) == 0
    capsys.readouterr()
    assert output_file.exists()
    assert json.loads(output_file.with_suffix(".in.run.json").read_text())["run_kwargs"]["n"] == 1
    assert main(["compile", str(input_file), "--output", str(input_file)]) == 2
    capsys.readouterr()
    scene["time_window"] = {}
    input_file.write_text(json.dumps(scene), "utf-8")
    assert main(["check", str(input_file)]) == 2
    assert not json.loads(capsys.readouterr().out)["valid"]


def test_cli_rejects_nonstandard_json_and_exports_schema(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"domain": {"size": [1, 1, Infinity]}}', "utf-8")
    assert main(["check", str(bad)]) == 2
    assert "not allowed" in json.loads(capsys.readouterr().out)["error"]
    schema = tmp_path / "scene.schema.json"
    assert main(["schema", "--output", str(schema)]) == 0
    assert json.loads(schema.read_text())["$id"].startswith("urn:gpr-workbench")


def test_cli_unicode_output_with_legacy_console_encoding(tmp_path):
    db = tmp_path / "names.sqlite3"
    result = subprocess.run(
        [sys.executable, "-m", "gpr_workbench", "names", "--db", str(db), "create-model", "--name", "Café · εr = 9"],
        env={**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"},
        capture_output=True,
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.decode("utf-8"))["display_name"] == "Café · εr = 9"
