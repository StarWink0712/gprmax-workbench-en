"""Public Agent preferences and local skills; secrets stay in the OS vault."""

import json
import re
from importlib.resources import files
from pathlib import Path

from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
import keyring
from keyring.errors import KeyringError
from .search import CUSTOM_ENDPOINTS, SEARCH_MODES, credential_slot, validate_endpoint


TOOL_GROUPS = {
    "scene": "Scene Inspection & Parameter Proposals",
    "experiments": "Experiment Staging & Queue Execution",
    "evidence": "Solver Logs & HDF5 Result Evidence",
}
BUILTIN_SKILLS = {
    "modeling": "FDTD Scene Modeling",
    "execution": "Validation & Solver Execution",
    "analysis": "Log & Radargram Analysis",
}


class AgentPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_groups: list[str] = Field(default_factory=lambda: list(TOOL_GROUPS))
    skills: list[str] = Field(default_factory=lambda: list(BUILTIN_SKILLS))
    skill_directories: list[str] = Field(default_factory=list)
    recursion_limit: int = Field(default=60, ge=8, le=200)
    web_enabled: bool = False
    # The legacy enabled flag distinguishes older Tavily configurations from new installs.
    web_provider: str = "tavily"
    web_endpoint: str = ""
    web_model: str = ""

    @field_validator("web_provider")
    @classmethod
    def known_search_provider(cls, value):
        if value not in SEARCH_MODES:
            raise ValueError("Unknown web search provider.")
        return value

    @model_validator(mode="after")
    def valid_search_endpoint(self):
        if self.web_enabled and self.web_provider in CUSTOM_ENDPOINTS:
            validate_endpoint(self.web_endpoint)
        return self


class AgentConfig:
    def __init__(self, directory):
        self.path = Path(directory) / "agent.json"
        self.vault = f"gpr-workbench:{Path(directory).resolve()}"
        self.session_keys: dict[str, str] = {}

    def load(self):
        if not self.path.exists():
            return AgentPreferences()
        return AgentPreferences.model_validate_json(self.path.read_text("utf-8"))

    def save(self, values):
        config = AgentPreferences.model_validate({**self.load().model_dump(), **values})
        if set(config.tool_groups) - TOOL_GROUPS.keys() or set(config.skills) - BUILTIN_SKILLS.keys():
            raise ValueError("Unknown tool group or built-in skill.")
        self.skill_files(config)  # Validate before changing saved preferences.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(config.model_dump_json(indent=2), "utf-8")
        temporary.replace(self.path)
        return config

    def web_secret(self, provider, endpoint=""):
        slot = credential_slot(provider, endpoint)
        try:
            return self.session_keys.get(slot) or keyring.get_password(self.vault, slot) or ""
        except KeyringError as exc:
            raise ValueError("Unable to read web search API key from system credential storage.") from exc

    def set_web_secret(self, provider, key, remember=True, *, endpoint=""):
        if not key.strip():
            return
        slot = credential_slot(provider, endpoint)
        try:
            if remember:
                keyring.set_password(self.vault, slot, key.strip())
                self.session_keys.pop(slot, None)
            else:
                if keyring.get_password(self.vault, slot):
                    keyring.delete_password(self.vault, slot)
                self.session_keys[slot] = key.strip()
        except KeyringError as exc:
            raise ValueError("Unable to save search key to system keychain; uncheck 'Remember key' and retry.") from exc

    def skill_files(self, config=None):
        config = config or self.load()
        result = {}
        root = files("gpr_workbench.agent").joinpath("skills")
        for name in config.skills:
            if name not in BUILTIN_SKILLS:
                raise ValueError(f"Unknown built-in skill: {name}")
            result[f"/skills/{name}/SKILL.md"] = root.joinpath(name, "SKILL.md").read_text("utf-8")
        for ordinal, value in enumerate(config.skill_directories):
            directory = Path(value).expanduser().resolve()
            if not directory.is_dir():
                raise ValueError(f"Skill directory does not exist: {directory}")
            paths = ([directory / "SKILL.md"] if (directory / "SKILL.md").is_file()
                     else sorted(directory.glob("*/SKILL.md")))
            if not paths:
                raise ValueError(f"No SKILL.md found in directory: {directory}")
            for path in paths:
                header = path.read_text("utf-8").split("---", 2)
                match = re.search(r"(?m)^name:\s*['\"]?([a-zA-Z0-9_-]+)['\"]?\s*$",
                                  header[1] if len(header) > 2 else "")
                if not match:
                    raise ValueError(f"Skill frontmatter is missing a valid 'name' field: {path}")
                name = match[1]
                virtual_root = f"/skills/{name}/"
                if any(key.startswith(virtual_root) for key in result):
                    raise ValueError(f"Duplicate skill name: {name}")
                for asset in sorted(path.parent.rglob("*")):
                    if asset.is_file():
                        if asset.stat().st_size > 256_000:
                            raise ValueError(f"Skill file exceeds 256 KB: {asset.name}")
                        result[f"{virtual_root}{asset.relative_to(path.parent).as_posix()}"] = (
                            asset.read_text("utf-8"))
                        if len(result) > 100:
                            raise ValueError("Total files across custom skills cannot exceed 100.")
        return result
