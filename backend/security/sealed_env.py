"""Keys in .env, kept sealed instead of in plain text (2.0 security check-up).

`.env` is a plain text file: an API key written there can be read by anything that can read the
project folder, and it ends up in copies and backups of it. Sealing moves such a value into
`.env.sealed`, next to `.env`, encrypted with Windows DPAPI (the same per-user encryption the
vault key and the saved tokens use), and leaves the line in `.env` empty with a note saying where
the value went. At start-up `load()` puts sealed values back into the environment -- only for
names `.env` leaves empty, so typing a new value into `.env` always wins.

Only names that look like secrets are offered (…_KEY, …_TOKEN, …_SECRET, …PASSWORD), never a
value is shown or logged, and nothing is changed unless the owner says so.

Old copies of .env beside it (".env.backup", ".env.old", "backup.env") hold the same kind of keys
in plain text, and ORION never reads them, so they are easy to forget. They are found too, and
sealing cleans them without losing anything: a key that is the same as the one in use is taken out
of the copy, and a different (older) one is moved into a sealed file beside it ("<copy>.sealed").
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List

SEALED_NAME = ".env.sealed"
NOTE = "# {name} is sealed in .env.sealed (Windows DPAPI). Put a value here to replace it."

_SECRET_NAME = re.compile(r"(?:^|_)(?:API_?KEY|ACCESS_?KEY|SECRET(?:_KEY)?|CLIENT_SECRET|TOKEN|PASSWORD|"
                          r"PASSPHRASE|PRIVATE_KEY)$", re.I)
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_REFERENCE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")


def is_secret_name(name: str) -> bool:
    return bool(_SECRET_NAME.search(name or ""))


def _value(raw: str) -> str:
    value = raw.strip()
    if " #" in value and not value.startswith(("'", '"')):
        value = value.split(" #", 1)[0].strip()
    return value.strip('"').strip("'")


def plain_secrets(env_path: Path) -> List[str]:
    """Names in .env that hold a secret-looking value in plain text (never the values)."""
    if not env_path.exists():
        return []
    names = []
    for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = _LINE.match(raw)
        if not match or raw.lstrip().startswith("#"):
            continue
        name, value = match.group(1), _value(match.group(2))
        if value and is_secret_name(name) and not _REFERENCE.match(value):
            names.append(name)
    return names


_NOT_COPIES = (".env", SEALED_NAME, SEALED_NAME + ".tmp", ".env.tmp")
_EXAMPLE_WORDS = ("example", "sample", "template", "dist")
COPY_NOTE_SAME = "# {name} was taken out of this old copy: it's the same as the one ORION uses."
COPY_NOTE_SEALED = "# {name} (not the one in use) is sealed in {sealed} (Windows DPAPI)."


def env_copies(root: Path) -> Dict[str, List[str]]:
    """Old copies of .env next to it, each with the secret names it holds in plain text (never values)."""
    found: Dict[str, List[str]] = {}
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return found
    for path in entries:
        lowered = path.name.lower()
        if lowered in _NOT_COPIES or lowered.endswith((".sealed", ".tmp")):
            continue
        if not (lowered.startswith(".env.") or lowered.endswith(".env")):
            continue
        if any(word in lowered for word in _EXAMPLE_WORDS):
            continue
        try:
            if not path.is_file() or path.stat().st_size > 1_000_000:
                continue
            names = plain_secrets(path)
        except OSError:
            continue
        if names:
            found[path.name] = names
    return found


def _in_use(env_path: Path) -> Dict[str, str]:
    """The values ORION uses now (.env, then .env.sealed), only to compare with in memory."""
    from ..core import secrets

    values: Dict[str, str] = {}
    for name, stored in _read_sealed(env_path.with_name(SEALED_NAME)).items():
        try:
            values[name] = secrets.unseal(stored)
        except Exception:
            continue
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _LINE.match(raw)
            if match and not raw.lstrip().startswith("#"):
                value = _value(match.group(2))
                if value:
                    values[match.group(1)] = value
    return values


def seal_copy(copy_path: Path, env_path: Path) -> Dict[str, List[str]]:
    """Take the plain-text keys out of an old copy of .env, losing nothing.

    Returns {"removed": names the same as in use, "sealed": names kept in "<copy>.sealed"}.
    Raises RuntimeError when this PC can't seal, so nothing is changed at all.
    """
    from ..core import secrets

    if not copy_path.exists() or copy_path.resolve().parent != env_path.resolve().parent:
        return {"removed": [], "sealed": []}
    current = _in_use(env_path)
    sealed_path = copy_path.with_name(copy_path.name + ".sealed")
    store = _read_sealed(sealed_path)
    removed: List[str] = []
    kept: List[str] = []
    out: List[str] = []
    for raw in copy_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True):
        match = _LINE.match(raw)
        if match and not raw.lstrip().startswith("#") and is_secret_name(match.group(1)):
            name, value = match.group(1), _value(match.group(2))
            if value and not _REFERENCE.match(value):
                ending = "\n" if raw.endswith("\n") else ""
                if current.get(name) == value:
                    removed.append(name)
                    out.append(COPY_NOTE_SAME.format(name=name) + "\n")
                else:
                    stored = secrets.seal(value)
                    if not stored.startswith(secrets.PREFIX):
                        raise RuntimeError("This PC can't seal secrets (Windows DPAPI isn't available), "
                                           "so nothing was changed.")
                    if secrets.unseal(stored) != value:
                        raise RuntimeError(f"{name} didn't read back the same after sealing, so nothing was changed.")
                    store[name] = stored
                    kept.append(name)
                    out.append(COPY_NOTE_SEALED.format(name=name, sealed=sealed_path.name) + "\n")
                out.append(f"{name}={ending}")
                continue
        out.append(raw)
    if not removed and not kept:
        return {"removed": [], "sealed": []}
    if kept:                                   # the sealed values are safe before the plain ones go
        temp = sealed_path.with_name(sealed_path.name + ".tmp")
        temp.write_text(json.dumps(store, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(temp, sealed_path)
    temp_copy = copy_path.with_name(copy_path.name + ".tmp")
    temp_copy.write_text("".join(out), encoding="utf-8")
    os.replace(temp_copy, copy_path)
    return {"removed": removed, "sealed": kept}


def copies_said(done: Dict[str, Dict[str, List[str]]]) -> str:
    """'Cleaned .env.backup: …' for what seal_copy did to each copy."""
    parts = []
    for name, result in done.items():
        bits = []
        if result.get("removed"):
            bits.append(f"took out {', '.join(result['removed'])} (the same as in use)")
        if result.get("sealed"):
            bits.append(f"sealed {', '.join(result['sealed'])} in {name}.sealed (not the ones in use)")
        if bits:
            parts.append(f"{name}: " + "; ".join(bits))
    return ("Cleaned the old copies of .env. " + ". ".join(parts) + ".") if parts else ""


def _read_sealed(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def sealed_names(env_path: Path) -> List[str]:
    return sorted(_read_sealed(env_path.with_name(SEALED_NAME)))


def seal(env_path: Path, names: List[str]) -> List[str]:
    """Move these names' values from .env into .env.sealed. Returns the names sealed.

    Raises RuntimeError when this PC can't seal (not Windows), so nothing is moved at all.
    """
    from ..core import secrets

    wanted = {n for n in names if is_secret_name(n)}
    if not wanted or not env_path.exists():
        return []
    lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    sealed_path = env_path.with_name(SEALED_NAME)
    store = _read_sealed(sealed_path)
    moved: List[str] = []
    out: List[str] = []
    for raw in lines:
        match = _LINE.match(raw)
        if match and not raw.lstrip().startswith("#") and match.group(1) in wanted:
            name, value = match.group(1), _value(match.group(2))
            if value and not _REFERENCE.match(value):
                stored = secrets.seal(value)
                if not stored.startswith(secrets.PREFIX):
                    raise RuntimeError("This PC can't seal secrets (Windows DPAPI isn't available), "
                                       "so nothing was moved.")
                if secrets.unseal(stored) != value:
                    raise RuntimeError(f"{name} didn't read back the same after sealing, so nothing was moved.")
                store[name] = stored
                moved.append(name)
                ending = "\n" if raw.endswith("\n") else ""
                out.append(NOTE.format(name=name) + "\n")
                out.append(f"{name}={ending}")
                continue
        out.append(raw)
    if not moved:
        return []
    # The sealed copy is written (and readable) before the plain one is taken away.
    temp = sealed_path.with_name(SEALED_NAME + ".tmp")
    temp.write_text(json.dumps(store, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temp, sealed_path)
    temp_env = env_path.with_name(env_path.name + ".tmp")
    temp_env.write_text("".join(out), encoding="utf-8")
    os.replace(temp_env, env_path)
    return moved


def load(env_path: Path) -> List[str]:
    """Put sealed values into the environment for names .env leaves empty. Never raises."""
    try:
        store = _read_sealed(env_path.with_name(SEALED_NAME))
    except Exception:
        return []
    if not store:
        return []
    from ..core import secrets

    from ..core.rebrand import new_name

    loaded = []
    for name, stored in store.items():
        name = new_name(name)                 # sealed while it was JARVIS: JARVIS_PASSWORD is ORION_PASSWORD now
        if os.environ.get(name):
            continue
        try:
            value = secrets.unseal(stored)
        except Exception:
            continue                          # sealed by another Windows account: leave it unset
        if value:
            os.environ[name] = value
            loaded.append(name)
    return loaded
