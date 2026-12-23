"""Configuration, paths, environment loading, and concept normalization tables."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CATALOG_PATH = BASE_DIR / "data" / "problems.json"
DB_PATH = BASE_DIR / "state.db"
ENV_PATH = BASE_DIR / ".env"

DIFF_WEIGHT = {"Medium": 3.0, "Easy": 1.2, "Hard": 1.8}
DIFF_RANK = {"Easy": 1, "Medium": 2, "Hard": 3}
DECAY_THRESHOLD = 0.80

NON_DSA_TAGS = {"JavaScript", "Database", "Shell", "Concurrency", "pandas"}

CONCEPT_TIERS = {
    # Tier 0: Foundations
    "Array": 0, "String": 0, "Hash Table": 0, "Hashing": 0, "Hash Function": 0,
    "Math": 0, "Two Pointers": 0, "Sorting": 0, "Simulation": 0, "Counting": 0,
    "Matrix": 0, "Bit Manipulation": 0, "Enumeration": 0, "Brute-Force Search": 0,
    "Bubble Sort": 0, "Counting Sort": 0, "Bucket Sort": 0, "Radix Sort": 0,
    "Boyer–Moore Majority Vote Algorithm": 0, "Greatest Common Divisor": 0,
    # Tier 1: Core Linear & Search
    "Sliding Window": 1, "Stack": 1, "Queue": 1, "Linked List": 1,
    "Doubly-Linked List": 1, "Binary Search": 1, "Prefix Sum": 1, "Recursion": 1,
    "Greedy": 1, "Interval": 1, "Merge Sort": 1, "Quicksort": 1, "Quickselect": 1,
    "Timsort": 1, "Floyd's Cycle Finding Algorithm": 1, "Interactive": 1, "Iterator": 1,
    "Bracket Sequences": 1, "Ternary Search": 1,
    # Tier 2: Trees, Heaps & Backtracking
    "Tree": 2, "Binary Tree": 2, "Binary Search Tree": 2, "Ordered Set": 2,
    "Heap (Priority Queue)": 2, "Backtracking": 2, "Monotonic Stack": 2,
    "Divide and Conquer": 2, "Design": 2, "Data Stream": 2, "Lowest Common Ancestor": 2,
    "Tournament Sort": 2, "Randomized": 2,
    # Tier 3: Graphs, DP & Tries
    "Graph": 3, "DFS": 3, "BFS": 3, "Union-Find": 3, "Topological Sort": 3,
    "Dynamic Programming": 3, "Memoization": 3, "Trie": 3, "0-1 Knapsack": 3,
    "1-D Dynamic Programming": 3, "2-D Dynamic Programming": 3, "Complete Knapsack": 3,
    "Knapsack Problem": 3, "DP on Trees": 3, "Longest Common Subsequence": 3,
    "Longest Increasing Subsequence": 3, "Bipartite Graph": 3, "Bidirectional Search": 3,
    "Directed Acyclic Graph": 3, "Graph Coloring": 3, "0-1 BFS": 3,
    # Tier 4: Advanced / CP
    "Shortest Path": 4, "Minimum Spanning Tree": 4, "Segment Tree": 4,
    "Binary Indexed Tree": 4, "Bitmask": 4, "Monotonic Queue": 4,
    "Game Theory": 4, "Geometry": 4, "Number Theory": 4, "Combinatorics": 4,
    "Rolling Hash": 4, "String Matching": 4, "Z Algorithm": 4, "Sweep Line": 4,
    "Dijkstra's Algorithm": 4, "Bellman–Ford Algorithm": 4, "Floyd–Warshall Algorithm": 4,
    "Kruskal's Algorithm": 4, "Prim's Algorithm": 4, "Borůvka's Algorithm": 4,
    "Tarjan's SCC Algorithm": 4, "Kosaraju's Algorithm": 4, "Strongly Connected Component": 4,
    "Biconnected Component": 4, "Bridge (Graph)": 4, "Eulerian Circuit": 4,
    "Eulerian Graph": 4, "Eulerian Path": 4, "Semi-Eulerian Graph": 4,
    "Hamiltonian Path": 4, "Binary Lifting": 4, "Cartesian Tree": 4, "Treap": 4,
    "K-D Tree": 4, "Persistent Data Structure": 4, "Sqrt Decomposition": 4,
    "Range Minimum/Maximum Query": 4, "Aho–Corasick Algorithm": 4,
    "Knuth–Morris–Pratt Algorithm": 4, "Boyer–Moore String-Search Algorithm": 4,
    "Manacher": 4, "Suffix Array": 4, "Suffix Automaton": 4, "Suffix Tree": 4,
    "Algorithm X": 4, "Dancing Links": 4, "Euclidean Algorithm": 4,
    "Primality Test": 4, "Prime Number Sieve": 4, "Sieve Theory": 4,
    "Pigeonhole Principle": 4, "Probability and Statistics": 4, "Minimax": 4,
    "Zero-Sum Game": 4, "Hungarian Algorithm": 4, "Successive Shortest Path Algorithm": 4,
}

CONCEPT_ALIASES = {
    "Trees": "Tree",
    "Tries": "Trie",
    "Graphs": "Graph",
    "Advanced Graphs": "Graph",
    "Graph Theory": "Graph",
    "Arrays & Hashing": "Array",
    "Linked Lists": "Linked List",
    "Intervals": "Interval",
    "Heaps": "Heap (Priority Queue)",
    "Heap / Priority Queue": "Heap (Priority Queue)",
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

# Curated high-frequency company interview problems prioritized in both new picks and solved revisions.
CORE_INTERVIEW_150 = frozenset({
    "contains-duplicate", "valid-anagram", "two-sum", "group-anagrams", "top-k-frequent-elements",
    "product-of-array-except-self", "valid-sudoku", "longest-consecutive-sequence",
    "valid-palindrome", "two-sum-ii-input-array-is-sorted", "3sum", "container-with-most-water", "trapping-rain-water",
    "best-time-to-buy-and-sell-stock", "longest-substring-without-repeating-characters",
    "longest-repeating-character-replacement", "permutation-in-string", "minimum-window-substring", "sliding-window-maximum",
    "valid-parentheses", "min-stack", "evaluate-reverse-polish-notation", "generate-parentheses",
    "daily-temperatures", "car-fleet", "largest-rectangle-in-histogram",
    "binary-search", "search-a-2d-matrix", "koko-eating-bananas", "find-minimum-in-rotated-sorted-array",
    "search-in-rotated-sorted-array", "time-based-key-value-store", "median-of-two-sorted-arrays",
    "reverse-linked-list", "merge-two-sorted-lists", "reorder-list", "remove-nth-node-from-end-of-list",
    "copy-list-with-random-pointer", "add-two-numbers", "linked-list-cycle", "find-the-duplicate-number",
    "lru-cache", "merge-k-sorted-lists", "reverse-nodes-in-k-group",
    "invert-binary-tree", "maximum-depth-of-binary-tree", "diameter-of-binary-tree", "balanced-binary-tree",
    "same-tree", "subtree-of-another-tree", "lowest-common-ancestor-of-a-binary-search-tree",
    "binary-tree-level-order-traversal", "binary-tree-right-side-view", "count-good-nodes-in-binary-tree",
    "validate-binary-search-tree", "kth-smallest-element-in-a-bst",
    "construct-binary-tree-from-preorder-and-inorder-traversal", "binary-tree-maximum-path-sum",
    "serialize-and-deserialize-binary-tree",
    "implement-trie-prefix-tree", "design-add-and-search-words-data-structure", "word-search-ii",
    "kth-largest-element-in-a-stream", "last-stone-weight", "k-closest-points-to-origin",
    "kth-largest-element-in-an-array", "task-scheduler", "design-twitter", "find-median-from-data-stream",
    "subsets", "combination-sum", "permutations", "subsets-ii", "combination-sum-ii",
    "word-search", "palindrome-partitioning", "letter-combinations-of-a-phone-number", "n-queens",
    "number-of-islands", "max-area-of-island", "clone-graph", "rotting-oranges",
    "pacific-atlantic-water-flow", "surrounded-regions", "course-schedule", "course-schedule-ii",
    "redundant-connection", "word-ladder",
    "reconstruct-itinerary", "min-cost-to-connect-all-points", "network-delay-time",
    "swim-in-rising-water", "cheapest-flights-within-k-stops",
    "climbing-stairs", "min-cost-climbing-stairs", "house-robber", "house-robber-ii",
    "longest-palindromic-substring", "palindromic-substrings", "decode-ways", "coin-change",
    "maximum-product-subarray", "word-break", "longest-increasing-subsequence", "partition-equal-subset-sum",
    "unique-paths", "longest-common-subsequence", "best-time-to-buy-and-sell-stock-with-cooldown",
    "coin-change-ii", "target-sum", "interleaving-string", "longest-increasing-path-in-a-matrix",
    "distinct-subsequences", "edit-distance", "burst-balloons", "regular-expression-matching",
    "maximum-subarray", "jump-game", "jump-game-ii", "gas-station", "hand-of-straights",
    "merge-triplets-to-form-target-triplet", "partition-labels", "valid-parenthesis-string",
    "insert-interval", "merge-intervals", "non-overlapping-intervals",
    "rotate-image", "spiral-matrix", "set-matrix-zeroes", "happy-number", "plus-one",
    "powx-n", "multiply-strings", "detect-squares",
    "single-number", "number-of-1-bits", "counting-bits", "reverse-bits",
    "missing-number", "sum-of-two-integers", "reverse-integer",
})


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
