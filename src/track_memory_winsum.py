# -*- coding: utf-8 -*-
"""track_memory_winsum.py — Ghi log bộ nhớ theo từng vòng lặp cho 4 biến thể WIN-SUM.

Khác với đo "đỉnh bộ nhớ" (chỉ cho một số), script này lấy mẫu bên trong vòng lặp
nên thấy được đường cong tăng/giảm, chỗ nào nhảy bậc, và cấu trúc nào chiếm chỗ.

Ba đại lượng được ghi ở mỗi mẫu:
    current_kb  bộ nhớ đang sống tại thời điểm đó (đo bằng tracemalloc)
    peak_kb     đỉnh từ đầu lần chạy tới thời điểm đó
    blocks      số khối bộ nhớ đang cấp phát (sys.getallocatedblocks), đếm đối tượng

Chạy:
    python track_memory_winsum.py                 # dùng vec.csv (N = 512)
    python track_memory_winsum.py --n 2000        # dữ liệu ngẫu nhiên, N = 2000
    python track_memory_winsum.py --n 8000 --with-naive

Ghi ra hai tệp cạnh script:
    winsum_memory_log.csv   log đầy đủ các mẫu
    winsum_memory.png       biểu đồ bộ nhớ theo vòng lặp
"""
from __future__ import annotations

import argparse
import csv
import gc
import os
import random
import sys
import tracemalloc

sys.stdout.reconfigure(encoding="utf-8")

W = 30
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.join(ROOT, "results")
os.makedirs(RESULTS, exist_ok=True)
DEFAULT_CSV = os.path.join(ROOT, "data", "vec.csv")
LOG_OUT = os.path.join(RESULTS, "winsum_memory_log.csv")
PNG_OUT = os.path.join(RESULTS, "winsum_memory.png")


# ============================================================
# Dữ liệu
# ============================================================
def load_vec(path: str):
    data = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            data[int(row["i"])] = float(row["a"])
    n = max(data)
    return [0.0] + [data[i] for i in range(1, n + 1)], n


def gen_vec(n: int, seed: int = 0):
    rng = random.Random(seed)
    return [0.0] + [rng.random() for _ in range(n)]


# ============================================================
# Bốn biến thể, có gọi probe sau mỗi vòng
#   probe(t, facts, containers)
#     facts       số bộ dữ liệu đang được giữ
#     containers  số đối tượng chứa (set/dict) đang được giữ
# ============================================================
def naive(vec, n, probe=None, every=1):
    winsum = {(0, 0.0)}
    for t in range(n):
        new = set(winsum)                      # sao bản: đỉnh tạm thời = 2 lần
        for (i, a) in winsum:
            if i >= n:
                continue
            if i < W:
                new.add((i + 1, a + vec[i + 1]))
            else:
                new.add((i + 1, a + vec[i + 1] - vec[i - W + 1]))
        if new == winsum:
            break
        winsum = new
        if probe and t % every == 0:
            probe(t, len(winsum), 2)
    return max(winsum)[1]


def tempodl_unopt(vec, n, probe=None, every=1):
    versions = {0: {(0, 0.0)}}
    for t in range(n):
        versions[t + 1] = set()
        for (i, a) in versions[t]:
            if i < W:
                versions[t + 1].add((i + 1, a + vec[i + 1]))
            else:
                versions[t + 1].add((i + 1, a + vec[i + 1] - vec[i - W + 1]))
        if probe and t % every == 0:
            probe(t, t + 1, len(versions) + 1)
    (i, s), = versions[n]
    return s


def tempodl_sub(vec, n, probe=None, every=1):
    versions = {0: 0.0}
    for t in range(n):
        a = versions[t]
        if t < W:
            versions[t + 1] = a + vec[t + 1]
        else:
            versions[t + 1] = a + vec[t + 1] - vec[t - W + 1]
        if probe and t % every == 0:
            probe(t, t + 1, 1)
    return versions[n]


def tempodl_elim(vec, n, probe=None, every=1):
    winsum_new = 0.0
    for t in range(n):
        winsum = winsum_new
        if t < W:
            winsum_new = winsum + vec[t + 1]
        else:
            winsum_new = winsum + vec[t + 1] - vec[t - W + 1]
        if probe and t % every == 0:
            probe(t, 2, 0)
    return winsum_new


VARIANTS = [
    ("1. Naive", naive),
    ("2. TempoDL unopt", tempodl_unopt),
    ("3. Subsumption", tempodl_sub),
    ("4. Sub+Elim", tempodl_elim),
]


# ============================================================
# Ghi log
# ============================================================
def run_logged(fn, vec, n, every):
    """Chạy fn và ghi lại bộ nhớ tại mỗi mẫu.

    Chứa kết quả trong array kiểu C, cấp phát một lần trước khi bật tracemalloc.
    Nếu dùng list/dict để chứa log thì chính cái log cũng bị tính vào bộ nhớ đo được,
    làm đường cong của biến thể tiết kiệm bộ nhớ trông như đang tăng.
    """
    from array import array

    cap = n // every + 2
    log_t = array("q", [0]) * cap
    log_facts = array("q", [0]) * cap
    log_cont = array("q", [0]) * cap
    log_cur = array("d", [0.0]) * cap
    log_peak = array("d", [0.0]) * cap
    log_blk = array("q", [0]) * cap
    state = {"k": 0}

    gc.collect()
    blocks0 = sys.getallocatedblocks()
    tracemalloc.start()

    def probe(t, facts, containers):
        k = state["k"]
        if k >= cap:
            return
        cur, peak = tracemalloc.get_traced_memory()
        log_t[k] = t
        log_facts[k] = facts
        log_cont[k] = containers
        log_cur[k] = cur / 1024
        log_peak[k] = peak / 1024
        log_blk[k] = sys.getallocatedblocks() - blocks0
        state["k"] = k + 1

    result = fn(vec, n, probe, every)
    tracemalloc.stop()

    m = state["k"]
    rows = [{
        "t": log_t[i],
        "facts": log_facts[i],
        "containers": log_cont[i],
        "current_kb": log_cur[i],
        "peak_kb": log_peak[i],
        "blocks": log_blk[i],
    } for i in range(m)]
    return result, rows


def fmt(v, width, prec=2):
    if v >= 1024:
        return f"{v/1024:.{prec}f}MB".rjust(width)
    return f"{v:.{prec}f}K".rjust(width)


def main() -> int:
    ap = argparse.ArgumentParser(description="Ghi log bộ nhớ theo vòng lặp cho WIN-SUM")
    ap.add_argument("--n", type=int, default=None, help="N; bỏ trống để dùng vec.csv")
    ap.add_argument("--csv", default=DEFAULT_CSV)
    ap.add_argument("--samples", type=int, default=40, help="số mẫu trên mỗi biến thể")
    ap.add_argument("--with-naive", action="store_true", help="chạy cả naive khi N lớn")
    args = ap.parse_args()

    if args.n is None:
        vec, n = load_vec(args.csv)
        label = f"vec.csv (N = {n})"
    else:
        n = args.n
        vec = gen_vec(n)
        label = f"ngẫu nhiên, seed 0 (N = {n})"

    every = max(1, n // args.samples)

    print("=" * 84)
    print("GHI LOG BỘ NHỚ THEO TỪNG VÒNG LẶP — BÀI TOÁN WIN-SUM")
    print("=" * 84)
    print(f"  Dữ liệu       : {label}")
    print(f"  W             : {W}")
    print(f"  Cách lấy mẫu  : một mẫu sau mỗi {every} vòng")
    print(f"  Python        : {sys.version.split()[0]} | {sys.platform}")

    all_logs = {}
    summary = []

    for name, fn in VARIANTS:
        if name.startswith("1.") and n > 4000 and not args.with_naive:
            print(f"\n  Bỏ qua {name}: N = {n:,} quá lớn để chạy naive dưới tracemalloc")
            print("     (thêm --with-naive nếu vẫn muốn chạy)")
            continue

        result, rows = run_logged(fn, vec, n, every)
        all_logs[name] = rows
        if not rows:
            continue

        print()
        print("=" * 84)
        print(f"  {name}   —   kết quả = {result}")
        print("=" * 84)
        print(f"  {'vòng t':>8} | {'bộ':>7} | {'đối tượng chứa':>15} | "
              f"{'đang sống':>10} | {'đỉnh':>10} | {'khối':>10} | {'so đỉnh':>8}")

        marks = sorted({0, rows[0]["t"], rows[len(rows) // 4]["t"],
                        rows[len(rows) // 2]["t"], rows[3 * len(rows) // 4]["t"],
                        rows[-1]["t"]})
        for r in rows:
            if r["t"] not in marks:
                continue
            ratio = r["peak_kb"] / r["current_kb"] if r["current_kb"] > 1e-9 else float("nan")
            print(f"  {r['t']:>8,} | {r['facts']:>7,} | {r['containers']:>15,} | "
                  f"{fmt(r['current_kb'], 10)} | {fmt(r['peak_kb'], 10)} | "
                  f"{r['blocks']:>10,} | {ratio:>7.2f}x")

        summary.append({
            "name": name,
            "peak_kb": max(r["peak_kb"] for r in rows),
            "last_kb": rows[-1]["current_kb"],
            "last_facts": rows[-1]["facts"],
            "last_containers": rows[-1]["containers"],
            "last_blocks": rows[-1]["blocks"],
        })

    # ---------- so sánh giữa các biến thể ----------
    print()
    print("=" * 84)
    print("SO SÁNH ĐỈNH BỘ NHỚ GIỮA CÁC BIẾN THỂ")
    print("=" * 84)
    print(f"  {'Biến thể':<20} | {'đỉnh':>10} | {'bộ cuối':>9} | {'chứa cuối':>11} | so với đỉnh lớn nhất")
    base = max((s["peak_kb"] for s in summary), default=1)
    for s in summary:
        print(f"  {s['name']:<20} | {fmt(s['peak_kb'], 10)} | {s['last_facts']:>9,} | "
              f"{s['last_containers']:>11,} | {s['peak_kb']/base:>6.1%}")

    # ---------- ghi log ----------
    with open(LOG_OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["variant", "t", "facts", "containers", "current_kb", "peak_kb", "blocks"])
        for name, rows in all_logs.items():
            for r in rows:
                w.writerow([name, r["t"], r["facts"], r["containers"],
                            f"{r['current_kb']:.4f}", f"{r['peak_kb']:.4f}", r["blocks"]])
    print()
    print(f"  Đã ghi log: {LOG_OUT}")

    # ---------- vẽ biểu đồ ----------
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.8), dpi=150)
        colors = ["#c0392b", "#e67e22", "#2980b9", "#27ae60"]

        for (name, rows), color in zip(all_logs.items(), colors):
            if not rows:
                continue
            xs = [r["t"] for r in rows]
            ys = [max(r["current_kb"], 1e-3) for r in rows]
            ax1.plot(xs, ys, color=color, linewidth=2, label=name)
            ax2.plot(xs, [r["facts"] for r in rows], color=color, linewidth=2, label=name)

        ax1.set_yscale("log")
        ax1.set_xlabel("vòng lặp t")
        ax1.set_ylabel("bộ nhớ đang sống (KB, thang log)")
        ax1.set_title("Bộ nhớ theo từng vòng", loc="left", fontsize=11)
        ax1.grid(alpha=.3)
        ax1.legend(frameon=False, fontsize=9)

        ax2.set_yscale("log")
        ax2.set_xlabel("vòng lặp t")
        ax2.set_ylabel("số bộ đang giữ (thang log)")
        ax2.set_title("Số bộ dữ liệu đang giữ", loc="left", fontsize=11)
        ax2.grid(alpha=.3)

        for ax in (ax1, ax2):
            ax.spines[["top", "right"]].set_visible(False)

        fig.tight_layout()
        fig.savefig(PNG_OUT)
        print(f"  Đã vẽ biểu đồ: {PNG_OUT}")
    except ImportError:
        print("  Bỏ qua biểu đồ: chưa cài matplotlib")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
