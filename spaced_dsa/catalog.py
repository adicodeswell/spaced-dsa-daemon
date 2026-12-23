"""Catalog loading and canonical concept normalization."""

import json
import sys
from pathlib import Path

from spaced_dsa import config


def normalize_concept(name: str) -> str:
    return config.CONCEPT_ALIASES.get(name, name)


def normalize_concepts(names: list[str]) -> list[str]:
    seen = set()
    out = []
    for n in names:
        c = normalize_concept(n)
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def load_catalog(catalog_path: Path | None = None):
    path = catalog_path or config.CATALOG_PATH
    if not path.exists():
        sys.exit(f"Missing {path}. Run catalog fetch first.")
    catalog = json.loads(path.read_text(encoding="utf-8"))
    for p in catalog:
        p["concepts"] = normalize_concepts(p.get("concepts", []))
    return catalog
