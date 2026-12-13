"""Compact text of the Control Panel strategy cards for an LLM that trades the arena.

Reads control-panel-knowledge/strategies/*.yaml and keeps what a trader needs: name, source number, timeframe,
summary, per side the setup, entry, invalidation and the numeric parameters. Page references and the names of the
sources are dropped. The output is deterministic, so its SHA-256 pins the pack in the round record."""

import hashlib
import json
import sys
from pathlib import Path

import yaml


def _clip(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def card_text(card):
    lines = [f"[{card['id']}] {_clip(card.get('name'), 120)} (source {str(card.get('source', '')).replace('SRC-', '')}, timeframe {card.get('timeframe')})"]
    if card.get("summary"):
        lines.append("  " + _clip(card["summary"], 420))
    for side in card.get("sides") or []:
        parts = [f"{key}: {_clip(side.get(key), 220)}" for key in ("setup", "entry", "invalidation") if side.get(key)]
        if parts:
            lines.append(f"  {side.get('id', 'side')}: " + "; ".join(parts))
    params = [f"{p['id']}={p['value']}" for p in card.get("params") or [] if "value" in p]
    if params:
        lines.append("  params: " + ", ".join(params[:8]))
    return "\n".join(lines)


def build_pack(strategies_dir):
    cards = []
    for path in sorted(Path(strategies_dir).glob("*.yaml")):
        card = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(card, dict) and card.get("id"):
            cards.append(card)
    text = "\n".join(card_text(card) for card in cards)
    return text, len(cards)


if __name__ == "__main__":
    text, count = build_pack(sys.argv[1])
    out = Path(sys.argv[2])
    out.write_text(text, encoding="utf-8")
    print(json.dumps({"cards": count, "chars": len(text), "sha256": hashlib.sha256(text.encode()).hexdigest()}))
