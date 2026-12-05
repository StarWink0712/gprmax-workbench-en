"""Compile the research inventory without importing or evaluating engine code."""

import argparse
import ast
import hashlib
import json
from pathlib import Path


def signature_fields(arguments: str) -> tuple[list[dict], bool]:
    node = ast.parse(f"def constructor({arguments}): pass").body[0].args
    fields = []
    positional = node.posonlyargs + node.args
    defaults = [None] * (len(positional) - len(node.defaults)) + list(node.defaults)
    for arg, default in zip(positional + node.kwonlyargs, defaults + node.kw_defaults):
        if arg.arg == "self":
            continue
        field = {
            "name": arg.arg,
            "annotation": ast.unparse(arg.annotation) if arg.annotation else None,
            "required": default is None,
        }
        if default is not None:
            try:
                field["default"] = ast.literal_eval(default)
            except (ValueError, TypeError):
                field["default_expression"] = ast.unparse(default)
        fields.append(field)
    return fields, node.kwarg is not None


def build(source: Path) -> dict:
    raw = source.read_bytes()
    catalogue = json.loads(raw)
    api = []
    for entry in catalogue["python_api"]:
        release = entry.get("release_verification") or {}
        arguments = release.get("constructor_arguments")
        fields, open_kwargs = signature_fields(arguments) if arguments else ([], True)
        allowed = release.get("allowed_kwargs")
        if allowed:
            present = {field["name"] for field in fields}
            fields.extend(
                {"name": name, "annotation": None, "required": None,
                 "required_note": "Conditional requirements need dedicated semantic rules and cannot be inferred from the kwargs allowlist."}
                for name in allowed if name not in present
            )
        api.append({
            "id": entry["id"],
            "kind": entry["kind"],
            "role": "result" if entry["id"].split(".")[-1] in {
                "PortStudyResult", "EigenmodeStudyResult", "EmbeddedFarFieldBank",
                "ArrayStateResult", "ArrayFarFieldResult",
            } else "input_or_operation",
            "title": entry["id"].split(".")[-1],
            "category": entry.get("section_title", ""),
            "source_url": entry["source_url"],
            "release_source_url": release.get("source_url"),
            "parameters": fields,
            "accepts_kwargs": open_kwargs,
            "allowed_kwargs": allowed,
            "parameter_notes": entry.get("documented_parameter_notes", []),
            "result_attributes": entry.get("documented_attributes", []),
            "release_docstring": release.get("class_or_function_docstring"),
            "coverage": {
                "catalogued": True,
                "constructor_source_checked": release.get("status") == "constructor_source_checked",
                "structural_check": bool(arguments),
                "semantic_rules_complete": False,
                "engine_verified": False,
            },
        })
    return {
        "schema_version": "1.0-registry",
        "baseline": catalogue["baseline"],
        "research_date": catalogue["research_date"],
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "counts": catalogue["counts"],
        "hash_commands": [
            {key: entry.get(key) for key in
             ("id", "title", "category", "source_url", "release_source_url", "syntax_and_examples",
              "parameter_notes")}
            for entry in catalogue["hash_commands"]
        ],
        "python_api": api,
        "documented_api_members": catalogue["documented_api_members"],
        "toolboxes": [
            {key: entry.get(key) for key in ("id", "title", "source_url")}
            for entry in catalogue["toolboxes"]
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    result = build(args.source)
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"output": str(args.destination), "api_entries": len(result["python_api"]),
                      "hash_commands": len(result["hash_commands"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
