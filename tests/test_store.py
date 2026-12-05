import sqlite3
from copy import deepcopy

import pytest

from gpr_workbench.store import ExperimentStore


def test_names_survive_restart_and_rename_keeps_relationships(tmp_path, scene):
    database = tmp_path / "workbench.sqlite3"
    with ExperimentStore(database) as store:
        model = store.create_model(" Buried Metal Pipe in Wet Sand ")
        revision = store.save_revision(model["id"], scene)
        run = store.create_simulation("Buried Pipe · Initial Run", revision["id"])
        renamed = store.rename(run["id"], "Buried Pipe · 800 MHz", expected_version=1)
        assert renamed["id"] == run["id"]
        assert renamed["revision_id"] == run["revision_id"]
        assert renamed["artifact_path"] == run["artifact_path"]
        assert renamed["execution_status"] == "not_submitted"
    with ExperimentStore(database) as store:
        assert store.get(run["id"])["display_name"] == "Buried Pipe · 800 MHz"
        assert store.revision(revision["id"])["scene"]["waveforms"][0]["freq"] == 800_000_000
        assert len(store.name_history(run["id"])) == 2


def test_immutable_revisions_and_draft_changes(tmp_path, scene):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        model = store.create_model("Buried Pipe")
        first = store.save_revision(model["id"], scene)
        assert store.save_revision(model["id"], scene)["id"] == first["id"]
        run = store.create_simulation("Initial", first["id"])
        scene["waveforms"][0]["freq"] = "1 GHz"
        second = store.save_revision(model["id"], scene)
        assert second["number"] == 2
        assert second["content_sha256"] != first["content_sha256"]
        assert store.get(run["id"])["revision_id"] == first["id"]
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            store.connection.execute("UPDATE revisions SET number=7 WHERE id=?", (first["id"],))
        store.connection.rollback()
        store.rename(model["id"], "Renamed Model")
        assert store.revision(first["id"])["scene"]["display_name"] == first["scene"]["display_name"]


def test_collection_member_names_match_actual_parameters(tmp_path, scene):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        model = store.create_model("Buried Pipe")
        revision = store.save_revision(model["id"], scene)
        collection = store.create_collection("Buried Pipe · Center Frequency Sweep", revision["id"])
        variation = [{"path": "waveforms.0.freq", "label": "Center Frequency", "value": 800, "unit": "MHz"}]
        first = store.create_member(collection["id"], revision["id"], variation)
        second = store.create_member(collection["id"], revision["id"], variation)
        assert first["display_name"].endswith("Center Frequency=800 MHz · 001")
        assert second["display_name"].endswith("Center Frequency=800 MHz · 002")
        assert first["variations"][0]["value_si"] == 800_000_000
        store.rename(collection["id"], "Renamed Collection")
        assert store.get(first["id"])["display_name"] == first["display_name"]
        store.rename(first["id"], "Low-Frequency Control")
        assert store.get(first["id"])["variations"][0]["value_si"] == 800_000_000
        assert len(store.list_records(parent_id=collection["id"])) == 2
        wrong_value = deepcopy(variation)
        wrong_value[0]["value"] = 1000
        with pytest.raises(ValueError, match="does not match"):
            store.create_member(collection["id"], revision["id"], wrong_value)


@pytest.mark.parametrize("name", ["", "   ", "a\nb", "x" * 161, "a\u200bb"])
def test_invalid_names_are_rejected(tmp_path, name):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        with pytest.raises(ValueError):
            store.create_model(name)
        assert store.list_records() == []


def test_duplicate_unicode_names_and_literal_search(tmp_path):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        a = store.create_model("WetSand_10% · Café")
        b = store.create_model("WetSand_10% · Cafe\u0301")
        assert a["display_name"] == b["display_name"]
        assert a["id"] != b["id"]
        store.create_model("Dry Sand Layer")
        assert len(store.list_records(query="_10%")) == 2
        assert len(store.list_records(query="CAFÉ")) == 2
        assert store.list_records(query="' OR 1=1 --") == []


def test_foreign_relationships_and_rename_conflict(tmp_path, scene):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        model = store.create_model("Model")
        revision = store.save_revision(model["id"], scene)
        run = store.create_simulation("Simulation", revision["id"])
        with pytest.raises(ValueError, match="only belong to a 'collection'"):
            store.create_member(run["id"], revision["id"],
                                [{"path": "waveforms.0.freq", "label": "Frequency", "value": 800, "unit": "MHz"}])
        with pytest.raises(KeyError):
            store.create_simulation("Simulation", "missing")
        store.rename(run["id"], "Renamed")
        with pytest.raises(ValueError, match="version changed"):
            store.rename(run["id"], "Stale Edit", expected_version=1)
        assert store.get(run["id"])["display_name"] == "Renamed"


def test_member_units_follow_selected_parameter_schema(tmp_path, scene):
    with ExperimentStore(tmp_path / "db.sqlite3") as store:
        model = store.create_model("Model")
        revision = store.save_revision(model["id"], scene)
        collection = store.create_collection("Parameter Sweep", revision["id"])
        # Numeric equality alone must not allow centimetres to label a frequency.
        with pytest.raises(ValueError, match="is not valid for"):
            store.create_member(collection["id"], revision["id"], [
                {"path": "waveforms.0.freq", "label": "Frequency", "value": 80_000_000_000, "unit": "cm"}
            ])
        member = store.create_member(collection["id"], revision["id"], [
            {"path": "geometry.1.radius", "label": "Radius", "value": 30, "unit": "mm"}
        ])
        assert member["variations"][0]["value_si"] == 0.03
        with pytest.raises(ValueError, match="Metadata"):
            store.create_member(collection["id"], revision["id"], [
                {"path": "display_name", "label": "Name", "value": scene["display_name"], "unit": ""}
            ])
