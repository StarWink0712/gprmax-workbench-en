"""Persist public model configuration; credentials live in the OS keychain."""

import json
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

import keyring
from keyring.errors import KeyringError


class ModelConnections:
    def __init__(self, directory: Path):
        self.path = directory / "models.json"
        self.session_keys: dict[str, str] = {}
        self.service = f"gpr-workbench:{directory.resolve()}"

    def all(self, *, enabled_only=False):
        if not self.path.exists():
            return []
        rows = json.loads(self.path.read_text("utf-8"))
        return [row for row in rows if row["enabled"]] if enabled_only else rows

    def get(self, identifier):
        for row in self.all():
            if row["id"] == identifier:
                return row
        raise ValueError("Model connection does not exist; select a configured model.")

    def secret(self, identifier):
        if identifier in self.session_keys:
            return self.session_keys[identifier]
        try:
            return keyring.get_password(self.service, identifier) or ""
        except KeyringError as exc:
            raise ValueError("Unable to read system keychain; re-enter your API key in Settings.") from exc

    def save(self, *, name, provider, model, base_url, enabled=True,
             identifier=None, api_key="", remember_key=True):
        name, model, base_url = name.strip(), model.strip(), base_url.strip().rstrip("/")
        if not name or not model:
            raise ValueError("Display name and model ID are required.")
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Enter a valid HTTP(S) base URL without embedded credentials.")
        if parsed.query or parsed.fragment:
            raise ValueError("Base URL must not contain query parameters or fragments.")
        rows = self.all()
        previous = next((item for item in rows if item["id"] == identifier), None)
        if (previous and (previous["base_url"], previous["provider"]) != (base_url, provider)
                and not api_key.strip() and self.secret(identifier)):
            raise ValueError("Provider or base URL changed; please re-enter the API key for this connection.")
        identifier = identifier or uuid4().hex
        if api_key.strip():
            if remember_key:
                try:
                    keyring.set_password(self.service, identifier, api_key.strip())
                except KeyringError as exc:
                    raise ValueError("Failed to save API key in system keychain; uncheck 'Remember key' and retry.") from exc
                self.session_keys.pop(identifier, None)
            else:
                self.session_keys[identifier] = api_key.strip()
                # Replacing a remembered credential must not leave the old key active.
                try:
                    if keyring.get_password(self.service, identifier):
                        keyring.delete_password(self.service, identifier)
                except KeyringError as exc:
                    raise ValueError("Unable to clear previous credential from system keychain.") from exc
        row = dict(id=identifier, name=name, provider=provider, model=model,
                   base_url=base_url, enabled=bool(enabled))
        rows = [row if item["id"] == identifier else item for item in rows]
        if not any(item["id"] == identifier for item in rows):
            rows.append(row)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        temporary.replace(self.path)
        return row
