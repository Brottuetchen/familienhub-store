"""Files of the plugin (no database tables). Layout below ``<DATA_DIR>/plugin-data/advent/``::

    overrides.json              what an admin changed: riddles, reward texts (for everybody and per person)
    users/<user id>/<year>.json  one person's progress: {"days": {"5": {"attempts", "solved_at", "notified_at"}}}

Every person only ever reaches their own folder, the path is built from integers, never from what a browser sent.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict

_lock = threading.RLock()


def lock() -> threading.RLock:
    return _lock


def base_dir() -> Path:
    from app.config import settings

    return Path(settings.data_dir) / "plugin-data" / "advent"


def _read(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_overrides() -> Dict[str, Any]:
    data = _read(base_dir() / "overrides.json", {})
    for key in ("riddles", "rewards", "user_rewards"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


def write_overrides(data: Dict[str, Any]) -> None:
    _write(base_dir() / "overrides.json", data)


def progress_path(user_id: int, year: int) -> Path:
    return base_dir() / "users" / str(int(user_id)) / f"{int(year)}.json"


def read_progress(user_id: int, year: int) -> Dict[str, Any]:
    data = _read(progress_path(user_id, year), {})
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    return data


def write_progress(user_id: int, year: int, data: Dict[str, Any]) -> None:
    _write(progress_path(user_id, year), data)
