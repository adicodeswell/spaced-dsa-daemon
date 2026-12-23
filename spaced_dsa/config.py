"""Configuration, paths, environment loading, and concept normalization tables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CATALOG_PATH = BASE_DIR / "data" / "problems.json"
DB_PATH = BASE_DIR / "state.db"
ENV_PATH = BASE_DIR / ".env"

DIFF_WEIGHT = {"Medium": 3.0, "Easy": 1.2, "Hard": 1.8}
DIFF_RANK = {"Easy": 1, "Medium": 2, "Hard": 3}
DECAY_THRESHOLD = 0.70

NON_DSA_TAGS = {"JavaScript", "Database", "Shell", "Concurrency", "pandas"}

CONCEPT_TIERS = {
    # Tier 0: Foundations
    "Array": 0, "String": 0, "Hash Table": 0, "Hashing": 0, "Math": 0,
    "Two Pointers": 0, "Sorting": 0, "Simulation": 0, "Counting": 0,
    "Matrix": 0, "Bit Manipulation": 0,
    # Tier 1: Core Linear & Search
    "Sliding Window": 1, "Stack": 1, "Queue": 1, "Linked List": 1,
    "Binary Search": 1, "Prefix Sum": 1, "Recursion": 1, "Greedy": 1, "Interval": 1,
    # Tier 2: Trees, Heaps & Backtracking
    "Tree": 2, "Binary Tree": 2, "Binary Search Tree": 2,
    "Heap (Priority Queue)": 2, "Backtracking": 2, "Monotonic Stack": 2,
    "Divide and Conquer": 2, "Design": 2,
    # Tier 3: Graphs, DP & Tries
    "Graph": 3, "DFS": 3, "BFS": 3, "Union-Find": 3, "Topological Sort": 3,
    "Dynamic Programming": 3, "Memoization": 3, "Trie": 3,
    # Tier 4: Advanced / CP
    "Shortest Path": 4, "Minimum Spanning Tree": 4, "Segment Tree": 4,
    "Binary Indexed Tree": 4, "Bitmask": 4, "Monotonic Queue": 4,
    "Game Theory": 4, "Geometry": 4, "Number Theory": 4, "Combinatorics": 4,
    "Rolling Hash": 4, "String Matching": 4, "Z Algorithm": 4,
}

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
