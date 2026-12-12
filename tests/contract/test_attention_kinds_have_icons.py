"""The panel draws a kind-specific icon for every kind the server can put on the attention list."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from stackhull.lifecycle import attention

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
MODEL = ROOT / "frontend" / "src" / "pages" / "attention" / "model.ts"


def _import_registering_modules() -> None:
    """Import every module that adds a source, so ``_SOURCES`` is the list the running server has."""
    for path in sorted((SRC / "stackhull").rglob("*.py")):
        if "attention.register(" in path.read_text(encoding="utf-8"):
            parts = path.relative_to(SRC).with_suffix("").parts
            importlib.import_module(".".join(parts[:-1] if parts[-1] == "__init__" else parts))


def _panel_kinds() -> set[str]:
    text = MODEL.read_text(encoding="utf-8")
    table = re.search(r"KIND_ICONS\b[^=]*=\s*new Map<[^>]*>\(\[(.*?)\]\)", text, re.DOTALL)
    assert table, f"the kind-to-icon table is not where this test looks for it in {MODEL.relative_to(ROOT)}"
    return set(re.findall(r"\[\s*'([^']+)'\s*,", table.group(1)))


def test_every_attention_kind_the_server_registers_has_a_panel_icon():
    _import_registering_modules()
    # a source's items carry its registered name as their kind; only ``collect`` adds ``source.error`` itself
    server = set(attention._SOURCES) | {"source.error"}
    panel = _panel_kinds()
    assert panel, "no kinds were read from the panel's icon table"
    missing = sorted(server - panel)
    assert not missing, f"attention kinds the server sends with no icon in {MODEL.relative_to(ROOT)}: {missing}"
