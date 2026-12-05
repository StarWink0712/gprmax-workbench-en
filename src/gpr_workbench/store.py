"""SQLite identities, human names and frozen model revisions, independent of UI."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from .models import SceneConfig, normalize_name, scene_schema
from .units import UNITS, to_si
from .validation import check_scene


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def read_parameter(scene: dict, path: str):
    value = scene
    try:
        for part in path.split("."):
            value = value[int(part)] if isinstance(value, list) else value[part]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError(f"Parameter path does not exist: {path}") from exc
    return value


def parameter_definition(scene: dict, path: str) -> dict:
    """Resolve the selected scalar's contract, including geometry discriminators."""
    schema = scene_schema()
    definition, value = schema, scene

    def expand(node, actual):
        while "$ref" in node:
            node = schema["$defs"][node["$ref"].split("/")[-1]]
        if "discriminator" in node:
            discriminator = node["discriminator"]
            target = discriminator["mapping"][actual[discriminator["propertyName"]]]
            return schema["$defs"][target.split("/")[-1]]
        if "anyOf" in node:
            choices = [choice for choice in node["anyOf"] if choice.get("type") != "null"]
            if len(choices) == 1:
                return {**node, **expand(choices[0], actual)}
        return node

    try:
        for part in path.split("."):
            definition = expand(definition, value)
            if isinstance(value, list):
                index = int(part)
                if index < 0:
                    raise ValueError("Parameter index cannot be negative.")
                definition = (
                    definition["prefixItems"][index] if "prefixItems" in definition else definition["items"]
                )
                value = value[index]
            else:
                definition = definition["properties"][part]
                value = value[part]
        definition = expand(definition, value)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError(f"Parameter path cannot be selected for sweep: {path}") from exc
    if isinstance(value, (dict, list)) or value is None:
        raise ValueError("Only non-null scalar parameters can be swept, not whole objects or lists.")
    if path.split(".")[0] in {"display_name", "schema_version", "engine_version", "random_seed"}:
        raise ValueError("Metadata fields such as display_name, versions, and random_seed cannot be swept.")
    return definition


def checked_variations(scene: dict, variations: list[dict]) -> list[dict]:
    if not variations:
        raise ValueError("Sweep member requires at least one varied parameter.")
    normalized = []
    paths = set()
    for variation in variations:
        if set(variation) != {"path", "label", "value", "unit"}:
            raise ValueError("Each variation must contain 'path', 'label', 'value', and 'unit'.")
        path, unit = variation["path"], variation["unit"]
        if not isinstance(path, str) or path in paths or not isinstance(unit, str):
            raise ValueError("Parameter paths must be unique strings and unit must be a string.")
        label = normalize_name(variation["label"])
        value = variation["value"]
        definition = parameter_definition(scene, path)
        if isinstance(value, (dict, list)) or value is None:
            raise ValueError("Variation value must be a scalar.")
        if isinstance(value, bool) and definition.get("type") != "boolean":
            raise ValueError("Boolean values cannot be used for numeric physical variations.")
        if unit:
            standard_unit = definition.get("unit", "")
            dimension = next(
                (dimension for dimension, units in UNITS.items() if standard_unit in units), "dimensionless"
            )
            actual = to_si({"value": value, "unit": unit}, dimension)
        else:
            actual = value
        recorded = read_parameter(scene, path)
        # Labels must describe the member's actual frozen parameters.
        if isinstance(actual, (int, float)) and isinstance(recorded, (int, float)):
            import math
            equal = math.isclose(actual, recorded, rel_tol=1e-12, abs_tol=0)
        else:
            equal = actual == recorded
        if not equal:
            raise ValueError(f"Variation label value does not match frozen scene parameter: {path}")
        paths.add(path)
        normalized.append({**variation, "label": label, "value_si": actual})
    return normalized


def member_name(collection_name: str, variations: list[dict], ordinal: int) -> str:
    parts = []
    for variation in variations:
        value = variation["value"]
        value_text = f"{value:g}" if isinstance(value, (int, float)) else str(value)
        suffix = f" {variation['unit']}" if variation["unit"] else ""
        parts.append(f"{variation['label']}={value_text}{suffix}")
    return normalize_name(f"{collection_name} · {', '.join(parts)} · {ordinal:03d}")


class ExperimentStore:
    """Each store instance owns a connection; share services, not connections, across threads."""

    def __init__(self, database: str | Path, artifact_root: str | Path | None = None):
        self.database = Path(database).expanduser().resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.artifact_root = (
            Path(artifact_root).expanduser().resolve() if artifact_root else self.database.parent / "artifacts"
        )
        self.connection = sqlite3.connect(self.database, timeout=15)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA busy_timeout=15000")
        self._initialize()

    def _initialize(self):
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            self.connection.close()
            raise ValueError(f"Unsupported database schema version: {version}")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK(kind IN ('model','simulation','collection','member')),
                display_name TEXT NOT NULL,
                name_key TEXT NOT NULL,
                parent_id TEXT REFERENCES records(id),
                revision_id TEXT REFERENCES revisions(id),
                ordinal INTEGER,
                variations TEXT NOT NULL DEFAULT '[]',
                artifact_relpath TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                CHECK((kind = 'member' AND parent_id IS NOT NULL AND ordinal > 0)
                      OR (kind != 'member' AND parent_id IS NULL AND ordinal IS NULL)),
                CHECK((kind = 'model' AND revision_id IS NULL) OR (kind != 'model' AND revision_id IS NOT NULL)),
                UNIQUE(parent_id, ordinal)
            );
            CREATE TABLE IF NOT EXISTS revisions (
                id TEXT PRIMARY KEY,
                model_id TEXT NOT NULL REFERENCES records(id),
                number INTEGER NOT NULL,
                content_json TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(model_id, number),
                UNIQUE(model_id, content_sha256)
            );
            CREATE TABLE IF NOT EXISTS name_history (
                id INTEGER PRIMARY KEY,
                record_id TEXT NOT NULL REFERENCES records(id),
                old_name TEXT,
                new_name TEXT NOT NULL,
                changed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS records_name_key ON records(name_key);
            CREATE TRIGGER IF NOT EXISTS revisions_no_update
              BEFORE UPDATE ON revisions BEGIN SELECT RAISE(ABORT, 'model revisions are immutable'); END;
            PRAGMA user_version=1;
        """)

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @contextmanager
    def _transaction(self):
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    def _insert(self, kind, name, revision_id=None, parent_id=None, ordinal=None, variations=()):
        identifier, timestamp = str(uuid4()), now()
        display_name = normalize_name(name)
        self.connection.execute(
            """INSERT INTO records
               (id,kind,display_name,name_key,parent_id,revision_id,ordinal,variations,
                artifact_relpath,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (identifier, kind, display_name, display_name.casefold(), parent_id, revision_id,
             ordinal, canonical_json(list(variations)), identifier, timestamp, timestamp),
        )
        self.connection.execute(
            "INSERT INTO name_history(record_id,new_name,changed_at) VALUES(?,?,?)",
            (identifier, display_name, timestamp),
        )
        return identifier

    def create_model(self, name: str) -> dict:
        with self._transaction():
            identifier = self._insert("model", name)
        return self.get(identifier)

    def get(self, identifier: str) -> dict:
        row = self.connection.execute("SELECT * FROM records WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError(f"Record not found: {identifier}")
        result = dict(row)
        result["variations"] = json.loads(result["variations"])
        # Relative names are generated IDs, never user-controlled display strings.
        UUID(result["artifact_relpath"])
        result["artifact_path"] = str(self.artifact_root / result["artifact_relpath"])
        result["execution_status"] = "not_submitted" if result["kind"] != "model" else None
        return result

    def rename(self, identifier: str, name: str, expected_version: int | None = None) -> dict:
        display_name, timestamp = normalize_name(name), now()
        with self._transaction():
            record = self.get(identifier)
            if expected_version is not None and record["version"] != expected_version:
                raise ValueError("Record version changed concurrently; reload before renaming.")
            if record["display_name"] != display_name:
                self.connection.execute(
                    """UPDATE records SET display_name=?,name_key=?,updated_at=?,version=version+1 WHERE id=?""",
                    (display_name, display_name.casefold(), timestamp, identifier),
                )
                self.connection.execute(
                    "INSERT INTO name_history(record_id,old_name,new_name,changed_at) VALUES(?,?,?,?)",
                    (identifier, record["display_name"], display_name, timestamp),
                )
        return self.get(identifier)

    def list_records(self, kind: str | None = None, query: str = "", parent_id: str | None = None) -> list[dict]:
        clauses, values = [], []
        if kind is not None:
            if kind not in {"model", "simulation", "collection", "member"}:
                raise ValueError("Invalid record kind.")
            clauses.append("kind=?")
            values.append(kind)
        if parent_id is not None:
            clauses.append("parent_id=?")
            values.append(parent_id)
        if query:
            # instr treats user % and _ literally, unlike LIKE; Unicode casefold occurs in Python.
            import unicodedata
            clauses.append("instr(name_key,?)>0")
            values.append(unicodedata.normalize("NFC", query).casefold())
        sql = "SELECT id FROM records"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at,ordinal,id"
        return [self.get(row["id"]) for row in self.connection.execute(sql, values).fetchall()]

    def name_history(self, identifier: str) -> list[dict]:
        self.get(identifier)
        return [dict(row) for row in self.connection.execute(
            "SELECT old_name,new_name,changed_at FROM name_history WHERE record_id=? ORDER BY id", (identifier,)
        )]

    def save_revision(self, model_id: str, raw) -> dict:
        report = check_scene(raw)
        if not report.valid:
            raise ValueError("Invalid scene configuration cannot be saved as a frozen model revision.")
        scene = SceneConfig.model_validate(report.normalized_scene).model_dump(mode="json")
        content = canonical_json(scene)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        with self._transaction():
            if self.get(model_id)["kind"] != "model":
                raise ValueError("Model revisions can only belong to a 'model' record.")
            existing = self.connection.execute(
                "SELECT id FROM revisions WHERE model_id=? AND content_sha256=?", (model_id, digest)
            ).fetchone()
            if existing:
                identifier = existing["id"]
            else:
                identifier = str(uuid4())
                number = self.connection.execute(
                    "SELECT COALESCE(MAX(number),0)+1 FROM revisions WHERE model_id=?", (model_id,)
                ).fetchone()[0]
                self.connection.execute(
                    "INSERT INTO revisions VALUES(?,?,?,?,?,?)",
                    (identifier, model_id, number, content, digest, now()),
                )
        return self.revision(identifier)

    def revision(self, identifier: str) -> dict:
        row = self.connection.execute("SELECT * FROM revisions WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError(f"Model revision not found: {identifier}")
        result = dict(row)
        result["scene"] = json.loads(result.pop("content_json"))
        return result

    def _create_experiment(self, kind, name, revision_id):
        with self._transaction():
            self.revision(revision_id)
            identifier = self._insert(kind, name, revision_id=revision_id)
        return self.get(identifier)

    def create_simulation(self, name: str, revision_id: str) -> dict:
        return self._create_experiment("simulation", name, revision_id)

    def create_collection(self, name: str, base_revision_id: str) -> dict:
        return self._create_experiment("collection", name, base_revision_id)

    def create_member(self, collection_id: str, revision_id: str, variations: list[dict],
                      name: str | None = None) -> dict:
        with self._transaction():
            collection = self.get(collection_id)
            if collection["kind"] != "collection":
                raise ValueError("Sweep members can only belong to a 'collection' record.")
            revision = self.revision(revision_id)
            base_revision = self.revision(collection["revision_id"])
            if revision["model_id"] != base_revision["model_id"]:
                raise ValueError("Sweep members must reference revisions of the collection's base model.")
            changes = checked_variations(revision["scene"], variations)
            ordinal = self.connection.execute(
                "SELECT COALESCE(MAX(ordinal),0)+1 FROM records WHERE parent_id=?", (collection_id,)
            ).fetchone()[0]
            display_name = name if name is not None else member_name(collection["display_name"], changes, ordinal)
            identifier = self._insert("member", display_name, revision_id=revision_id,
                                      parent_id=collection_id, ordinal=ordinal, variations=changes)
        return self.get(identifier)
