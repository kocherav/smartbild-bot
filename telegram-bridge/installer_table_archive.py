"""Durable, content-addressed index of installer tables."""
import hashlib
import os
from datetime import datetime, timezone

import durable_json

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "installer_table_archive.json")


def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def record(file_path, sent_at=None, sender=None, path=DEFAULT_PATH):
    """Record a received table once by content. The original file remains untouched."""
    checksum = digest(file_path)
    with durable_json.locked(path):
        data = durable_json.read(path, lambda: {"version": 1, "files": []})
        files = data.setdefault("files", [])
        existing = next((item for item in files if item.get("sha256") == checksum), None)
        if existing:
            return existing
        entry = {
            "path": os.path.realpath(file_path), "sha256": checksum,
            "date": sent_at or datetime.now(timezone.utc).isoformat(), "sender": str(sender or ""),
        }
        files.append(entry)
        durable_json.save(path, data)
        return entry


def entries(path=DEFAULT_PATH):
    try:
        data = durable_json.read(path, lambda: {"version": 1, "files": []})
        return list(data.get("files") or []) if isinstance(data, dict) else []
    except (OSError, ValueError, TypeError):
        return []


def seed(paths, sent_at=None, sender=None, path=DEFAULT_PATH):
    result = []
    for file_path in paths:
        try:
            result.append(record(file_path, sent_at, sender, path))
        except OSError:
            continue
    return result
