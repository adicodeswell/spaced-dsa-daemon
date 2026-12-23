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


NON_DSA_TAGS = {"JavaScript", "Database", "Shell", "Concurrency", "pandas"}


def load_catalog(catalog_path: Path | None = None):
    path = catalog_path or config.CATALOG_PATH
    if not path.exists():
        sys.exit(f"Missing {path}. Run catalog fetch first.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    catalog = []
    for p in raw:
        raw_tags = set(p.get("concepts", []))
        if raw_tags.intersection(NON_DSA_TAGS):
            continue
        p["concepts"] = normalize_concepts(p.get("concepts", []))
        catalog.append(p)
    return catalog
