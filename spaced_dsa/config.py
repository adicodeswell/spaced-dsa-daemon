"""Configuration, paths, environment loading, and concept normalization tables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CATALOG_PATH = BASE_DIR / "data" / "problems.json"
DB_PATH = BASE_DIR / "state.db"
ENV_PATH = BASE_DIR / ".env"

DIFF_WEIGHT = {"Medium": 3.0, "Easy": 1.2, "Hard": 1.8}
DECAY_THRESHOLD = 0.70

CONCEPT_ALIASES = {
    "Trees": "Tree",
    "Tries": "Trie",
    "Graphs": "Graph",
    "Advanced Graphs": "Graph",
    "Arrays & Hashing": "Array",
    "Linked Lists": "Linked List",
    "Intervals": "Interval",
    "Heaps": "Heap (Priority Queue)",
    "Math & Geometry": "Math",
    "1-D DP": "Dynamic Programming",
    "2-D DP": "Dynamic Programming",
    "Depth-First Search": "DFS",
    "Breadth-First Search": "BFS",
}

PREREQUISITES = {
    "Topological Sort": ["Graph", "BFS", "DFS"],
    "Shortest Path": ["Graph", "BFS", "Heap (Priority Queue)"],
    "Minimum Spanning Tree": ["Graph", "Union-Find"],
    "Union-Find": ["Graph"],
    "Segment Tree": ["Tree", "Binary Search"],
    "Binary Indexed Tree": ["Tree", "Array"],
    "Trie": ["Tree", "String"],
    "Monotonic Stack": ["Stack", "Array"],
    "Sliding Window": ["Array", "Two Pointers"],
    "Backtracking": ["Recursion", "DFS"],
}


def load_env(env_path: Path | None = None):
    """Load key=value pairs from .env without requiring python-dotenv."""
    path = env_path or ENV_PATH
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
