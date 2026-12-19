"""Load ``.env`` key=value pairs into ``os.environ`` without overriding real env.

The CLI reads secrets from ``os.environ`` (see ``odds_api.resolve_api_key``). This
helper lets a repo ``.env`` supply defaults so an operator does not export the key
by hand every run. Existing environment values always win.
"""

from __future__ import annotations

import os
from pathlib import Path

from ceminiparlays.resources import REPO_ROOT


def parse_env_text(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def load_env_file(path: Path) -> int:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return 0
    loaded = 0
    for key, value in parse_env_text(text).items():
        if key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def load_dotenv_defaults(repo_root: Path | None = None) -> int:
    root = repo_root if repo_root is not None else REPO_ROOT
    return load_env_file(Path(root) / ".env")


_PREFERRED_ODDS_KEYS = ("THE_ODDS_API_KEY", "ODDS_API_KEY", "THEODDS_API_KEY")


def _is_odds_key_name(name: str) -> bool:
    upper = name.strip().upper()
    if upper in _PREFERRED_ODDS_KEYS:
        return True
    return "ODDS" in upper and "KEY" in upper


def odds_key_search_paths(repo_root: Path | None = None) -> list[Path]:
    """Places an Odds API key file may live. The list does not include values."""

    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    home = Path.home()
    return [
        root / ".env",
        root / "osint.env",
        root.parent / "osint.env",
        root.parent / ".env",
        home / "osint.env",
        home / ".config" / "osint.env",
        home / "Projects" / "osint.env",
        home / "Projects" / "OSINT WORKSPACE" / "osint.env",
        home / "Projects" / "OSINT WORKSPACE" / ".env",
        home / "Desktop" / "OSINT WORKSPACE" / "osint.env",
        home / "Desktop" / "OSINT WORKSPACE" / ".env",
    ]


def _pick_odds_key(pairs: dict[str, str]) -> tuple[str, str]:
    for name in _PREFERRED_ODDS_KEYS:
        value = pairs.get(name, "").strip()
        if value:
            return name, value
    for name, value in pairs.items():
        if _is_odds_key_name(name) and value.strip():
            return name, value.strip()
    return "", ""


def load_odds_api_key(paths: list[Path] | None = None) -> tuple[str, str]:
    """Set ``THE_ODDS_API_KEY`` from the environment or one odds-key file.

    Returns ``(source, key name)``. The value is not returned. An existing
    environment value wins. Only an odds-key name is copied out of a file.
    Other secrets in that file stay on disk.
    """

    current = os.environ.get("THE_ODDS_API_KEY", "").strip()
    if current:
        return "environment", "THE_ODDS_API_KEY"
    for name in _PREFERRED_ODDS_KEYS:
        value = os.environ.get(name, "").strip()
        if value:
            os.environ["THE_ODDS_API_KEY"] = value
            return "environment", name
    for name, value in list(os.environ.items()):
        if _is_odds_key_name(name) and value.strip():
            os.environ["THE_ODDS_API_KEY"] = value.strip()
            return "environment", name
    search = odds_key_search_paths() if paths is None else list(paths)
    for path in search:
        if not path.is_file():
            continue
        try:
            pairs = parse_env_text(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        name, value = _pick_odds_key(pairs)
        if not value:
            continue
        os.environ["THE_ODDS_API_KEY"] = value
        return str(path), name
    raise ValueError("THE_ODDS_API_KEY is unset")
