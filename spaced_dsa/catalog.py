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


NON_DSA_TAGS = config.NON_DSA_TAGS


def load_catalog(catalog_path: Path | None = None):
    path = catalog_path or config.CATALOG_PATH
    if not path.exists():
        sys.exit(f"Missing {path}. Run catalog fetch first.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    catalog = []
    for p in raw:
        if p.get("paid_only"):
            continue
        raw_tags = set(p.get("concepts", []))
        if raw_tags.intersection(NON_DSA_TAGS):
            continue
        p["concepts"] = normalize_concepts(p.get("concepts", []))
        p.setdefault("ac_rate", 50.0)
        catalog.append(p)
    return catalog


def save_catalog(catalog: list[dict], catalog_path: Path | None = None):
    path = catalog_path or config.CATALOG_PATH
    path.write_text(json.dumps(catalog, indent=2), encoding="utf-8")


def add_problem_if_missing(catalog: list[dict], prob: dict, catalog_path: Path | None = None) -> dict | None:
    """Append a newly solved problem to catalog + disk if it is free DSA and not already present."""
    if prob.get("paid_only") or set(prob.get("concepts", [])).intersection(NON_DSA_TAGS):
        return None
    slug = prob["slug"]
    for existing in catalog:
        if existing["slug"] == slug:
            return existing
    entry = {
        "order": len(catalog) + 1,
        "slug": slug,
        "title": prob["title"],
        "difficulty": prob["difficulty"],
        "ac_rate": round(float(prob.get("ac_rate", 50.0)), 1),
        "concepts": normalize_concepts(prob.get("concepts", [])),
        "leetcode_url": f"https://leetcode.com/problems/{slug}/",
    }
    catalog.append(entry)
    save_catalog(catalog, catalog_path)
    return entry
