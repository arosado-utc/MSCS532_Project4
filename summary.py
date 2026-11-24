"""
MSCS 532 - Project (Phase 4)
EmuCache consolidated results summary.

Phase 4 adds no new structures; it closes the project. This
script re-runs the four headline cases from the three phases
and writes one summary CSV (results4/phase_summary.csv) and
one figure (plots4/final_summary.png):

    (a) capacity sweep, LRU vs history cache, Phase 3
    (b) level chain, fetches per level, Phase 3
    (c) patch storm, page vs interval watcher, Phase 3
    (d) hub cliff, the Phase 2 working-set result

The numbers feed the performance analysis section of the
final report, and the figure is Figure 6 there.

Run:  python3 summary.py
"""

import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from cache import LRUCache
from emulator import Emulator
from history import HistoryCache
from interval import IntervalWatcher
from smc import PageWatcher
from stress import level_chain, mixed_scan, patch_storm
from workloads import hub_game

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results4")
PLOTS = os.path.join(HERE, "plots4")

CAPACITIES = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24]
LEVELS = [2, 3, 4, 5, 6]
PATCH_CYCLES = [3, 5, 10, 20]
HUB_CAPACITIES = [1, 2, 3, 4, 5, 6, 7, 8]


def run_case(builder, cache, watcher=None):
    """Run one workload once and return the event counters."""
    emu = Emulator(builder(), cache=cache, watcher=watcher)
    emu.run()
    s = emu.stats
    fetches = s["hits"] + s["misses"]
    return {"fetches": fetches, "hits": s["hits"], "misses": s["misses"],
            "evictions": s["evictions"],
            "invalidations": s["invalidations"]}


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case", "label", "x", "metric", "value"])
        w.writerows(rows)


def main():
    rows = []

    # (a) capacity sweep, Phase 3
    cap = {"LRU": [], "history": []}
    for c in CAPACITIES:
        for label, cache_cls in (("LRU", LRUCache), ("history", HistoryCache)):
            if label == "history" and c < 2:
                continue  # HistoryCache needs capacity >= 2
            r = run_case(lambda: mixed_scan(4, 15, 3), cache_cls(c))
            rate = 100.0 * r["hits"] / r["fetches"]
            cap[label].append((c, rate))
            rows.append(["capacity_sweep", label, c, "hit_rate_pct",
                         round(rate, 2)])

    # (b) level chain, Phase 3
    levels = {"LRU": [], "history": []}
    for l in LEVELS:
        for label, cache_cls in (("LRU", LRUCache), ("history", HistoryCache)):
            r = run_case(lambda: level_chain(l), cache_cls(8))
            levels[label].append((l, r["fetches"]))
            rows.append(["level_chain", label, l, "fetches",
                         r["fetches"]])

    # (c) patch storm, Phase 3
    storm = {"page": [], "interval": []}
    for c in PATCH_CYCLES:
        for label, watcher in (("page", PageWatcher(page_size=32)),
                               ("interval", IntervalWatcher())):
            r = run_case(lambda: patch_storm(c, 20), LRUCache(8), watcher)
            storm[label].append((c, r["invalidations"]))
            rows.append(["patch_storm", label, c, "invalidations",
                         r["invalidations"]])

    # (d) hub cliff, Phase 2
    hub = []
    for c in HUB_CAPACITIES:
        r = run_case(lambda: hub_game(30), LRUCache(c))
        rate = 100.0 * r["hits"] / r["fetches"]
        hub.append((c, rate))
        rows.append(["hub_cliff", "LRU", c, "hit_rate_pct",
                     round(rate, 2)])

    write_csv(os.path.join(RESULTS, "phase_summary.csv"), rows)

    fig, axes = plt.subplots(2, 2, figsize=(9, 7))
    ax = axes[0][0]
    for label, color in (("LRU", "tab:blue"), ("history", "tab:orange")):
        pts = cap[label]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o",
                color=color, label=label)
    ax.set_title("Capacity sweep: mixed scan, LRU vs history")
    ax.set_xlabel("Cache capacity")
    ax.set_ylabel("Hit rate (%)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)

    ax = axes[0][1]
    for label, color in (("LRU", "tab:blue"), ("history", "tab:orange")):
        pts = levels[label]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o",
                color=color, label=label)
    ax.set_title("Level chain: fetches versus level count")
    ax.set_xlabel("Levels")
    ax.set_ylabel("Fetches")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)

    ax = axes[1][0]
    for label, color in (("page", "tab:blue"), ("interval", "tab:green")):
        pts = storm[label]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o",
                color=color, label=label)
    ax.set_title("Patch storm: invalidations versus patch frequency")
    ax.set_xlabel("Patch cycles")
    ax.set_ylabel("Invalidations")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)

    ax = axes[1][1]
    ax.plot([p[0] for p in hub], [p[1] for p in hub], marker="o",
            color="tab:red")
    ax.set_title("Hub cliff: round-robin working set, LRU")
    ax.set_xlabel("Cache capacity")
    ax.set_ylabel("Hit rate (%)")
    ax.grid(alpha=0.3)

    fig.tight_layout()
    os.makedirs(PLOTS, exist_ok=True)
    fig.savefig(os.path.join(PLOTS, "final_summary.png"), dpi=150)
    plt.close(fig)
    print(f"wrote results4/phase_summary.csv ({len(rows)} rows)")
    print("wrote plots4/final_summary.png")


if __name__ == "__main__":
    main()
