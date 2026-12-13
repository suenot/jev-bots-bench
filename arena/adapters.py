"""Hourly variants of the pinned weekly adapters.

The weekly benchmark pins each adapter file by SHA-256 (results/model-provenance.json). The arena asks the same models
a one-hour question, so the horizon wording of the task name and of the two answer descriptions must change. Instead of
editing the pinned files, the arena checks the pin, replaces exactly these strings and writes the result next to the
original under a `.arena-` prefix (the copy keeps relative imports and the node_modules lookup of the original).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HOURLY_SUBSTITUTIONS = (
    ("next_7_day_price_direction", "next_1_hour_price_direction"),
    ("The next seven-day return", "The next one-hour return"),
)


def pinned_sha(provenance_path: Path, model_id: str) -> tuple[str, str]:
    data = json.loads(Path(provenance_path).read_text())
    for model in data["models"]:
        if model["id"] == model_id:
            return model["adapter_path"], model["adapter_sha256"]
    extra = Path(__file__).resolve().parent / "extra-pins.json"
    if extra.is_file():
        for model in json.loads(extra.read_text())["models"]:
            if model["id"] == model_id:
                return model["adapter_path"], model["adapter_sha256"]
    raise KeyError(f"no provenance for {model_id}")


def hourly_source(source: bytes, expected_sha: str) -> bytes:
    """The pinned adapter with the hourly wording. Refuses a file that does not match its pin or has no horizon text."""
    actual = hashlib.sha256(source).hexdigest()
    if actual != expected_sha:
        raise ValueError(f"adapter differs from its pin: {actual} != {expected_sha}")
    text = source.decode("utf-8")
    if HOURLY_SUBSTITUTIONS[0][0] not in text:
        raise ValueError("adapter has no weekly task name to replace")
    for old, new in HOURLY_SUBSTITUTIONS:
        text = text.replace(old, new)
    return text.encode("utf-8")


def materialize(repo_root: Path, provenance_path: Path, model_id: str) -> Path:
    relative, expected = pinned_sha(provenance_path, model_id)
    source_path = Path(repo_root) / relative
    target = source_path.with_name(".arena-" + source_path.name)
    target.write_bytes(hourly_source(source_path.read_bytes(), expected))
    return target
