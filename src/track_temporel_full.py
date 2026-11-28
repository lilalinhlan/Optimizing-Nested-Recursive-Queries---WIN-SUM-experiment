# -*- coding: utf-8 -*-
"""track_temporel_full.py — Ghi log bộ nhớ cho cả sáu bước quy trình Temporel.

Phần A — bộ nhớ phía bộ biên dịch, đo sau mỗi bước 0..6.
    Đây là MÔ HÌNH bằng Python, không phải Temporel thật (Temporel viết bằng OCaml,
    không có mã nguồn công khai). Số luật, số phiên bản, số dòng là số đếm chính xác
    theo đúng phép biến đổi của bài báo. Cột KB chỉ mang tính chỉ báo và chỉ so sánh
    được giữa các bước trong chính bảng này, vì chi phí một đối tượng Python khác
    chi phí một nút AST trong OCaml.

Phần B — bộ nhớ dữ liệu lúc chạy, lấy mẫu bên trong từng vòng lặp, cho bốn biến thể.
    Đây là phần số liệu dùng được để so sánh giữa các bước.

Chạy:
    python track_temporel_full.py                    # vec.csv, n = 512
    python track_temporel_full.py --n 2000
    python track_temporel_full.py --n 8000 --with-naive

Ghi ra:
    temporel_phases.csv          một dòng cho mỗi bước của quy trình
    winsum_runtime_memory.csv    một dòng cho mỗi mẫu trong vòng lặp
    track_temporel_full.log      toàn bộ bảng in ra, kèm thời gian, phiên bản Python,
                                 nền tảng, n, W, mức lấy mẫu
"""
from __future__ import annotations

import argparse
import csv
import gc
import os
import platform
import random
import sys
import time
import tracemalloc
from array import array
from dataclasses import dataclass

sys.stdout.reconfigure(encoding="utf-8")

W = 30
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.join(ROOT, "results")
os.makedirs(RESULTS, exist_ok=True)
DEFAULT_CSV = os.path.join(ROOT, "data", "vec.csv")
PHASES_OUT = os.path.join(RESULTS, "temporel_phases.csv")
RUNTIME_OUT = os.path.join(RESULTS, "winsum_runtime_memory.csv")
LOG_OUT = os.path.join(RESULTS, "track_temporel_full.log")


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
# Phần A — mô hình bộ biên dịch
# ============================================================
@dataclass(frozen=True, slots=True)
class Atom:
    pred: str
    terms: tuple


@dataclass(frozen=True, slots=True)
class Rule:
    head: Atom
    body: tuple = ()


def winsum_program():
    """Ba luật của WIN-SUM cộng truy vấn, đúng như Hình 8c của bài báo."""
    def w(terms):
        return Atom("winsum", terms)

    return [
        Rule(w((0, 0.0))),
        Rule(w(("i+1", "s")), (w(("i", "a'")), Atom("vec", ("i+1", "a")))),
        Rule(w(("i+1", "s")),
             (w(("i", "a'")), Atom("vec", ("i+1", "a1")), Atom("vec", ("i-W+1", "a2")))),
        Rule(Atom("query", ("s",)), (w(("last", "s")),)),
    ]


def count_atoms(rules) -> int:
    return sum(1 + len(r.body) for r in rules)


def dependency_graph(rules) -> dict:
    g: dict[str, set] = {}
    for r in rules:
        g.setdefault(r.head.pred, set())
        for a in r.body:
            g[r.head.pred].add(a.pred)
            g.setdefault(a.pred, set())
    return g


def tarjan_scc(graph: dict):
    index, low, stack, on, out = {}, {}, [], set(), []
    counter = [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            out.append(sorted(comp))

    for v in list(graph):
        if v not in index:
            strong(v)
    return out


def stratify(graph: dict, sccs):
    comp_of = {p: k for k, comp in enumerate(sccs) for p in comp}

    levels = {k: 0 for k in range(len(sccs))}
    changed = True
    while changed:
        changed = False
        for v, deps in graph.items():
            for d in deps:
                if comp_of[d] == comp_of[v]:
                    continue
                need = levels[comp_of[d]] + 1
                if levels[comp_of[v]] < need:
                    levels[comp_of[v]] = need
                    changed = True
    return levels, comp_of


def temporalize(n: int):
    """Bước 3: sinh n+1 phiên bản, mỗi phiên bản giữ một dòng (i, s)."""
    return [[(t, None)] for t in range(n + 1)]


def codegen(n: int, w: int) -> str:
    """Bước 6: sinh mã Julia cho chương trình đã tối ưu."""
    return "\n".join([
        "# Julia, do Temporel sinh — dạng rút gọn",
        "s  = 0.0",
        "sp = 0.0",
        f"for i in 0:{n - 1}",
        "    s = sp",
        f"    if i < {w}",
        "        sp = s + vecA[i+1]",
        "    else",
        f"        sp = s + vecA[i+1] - vecA[i-{w}+1]",
        "    end",
        "end",
        "return sp",
    ])


def footprint(build):
    """Đo một trạng thái bộ biên dịch, mỗi trạng thái đo độc lập từ đầu.

    Đo cộng dồn trong cùng một phiên tracemalloc bị nhiễu: cấu trúc cũ chưa được
    trả về ngay nên bước sau trông nặng hơn bước trước. Đo riêng từng trạng thái
    cho số so sánh được.
    """
    gc.collect()
    tracemalloc.start()
    obj = build()
    gc.collect()
    cur, peak = tracemalloc.get_traced_memory()
    blocks = sys.getallocatedblocks()
    tracemalloc.stop()
    del obj
    return cur / 1024, peak / 1024, blocks


def measure_compiler(n: int) -> tuple[list, str]:
    """Đo trạng thái bộ biên dịch sau mỗi bước, mỗi bước dựng lại từ đầu."""

    def state0():
        return winsum_program()

    def state1():
        p = winsum_program()
        return (p, dependency_graph(p))

    def state2():
        p = winsum_program()
        g = dependency_graph(p)
        s = tarjan_scc(g)
        lv, _ = stratify(g, s)
        return (p, g, s, lv)

    def state3():
        return (winsum_program(), temporalize(n))

    def state4():
        return (winsum_program(), temporalize(n), f"vòng lặp {n} bước")

    def state5a():
        return (winsum_program(), [[(None,)] for _ in range(n + 1)])

    def state5b():
        return (winsum_program(), [[(None,)], [(None,)]])

    def state6():
        return (winsum_program(), codegen(n, W))

    base_kb, _, base_blocks = footprint(lambda: None)

    program = winsum_program()
    graph = dependency_graph(program)
    n_scc = len(tarjan_scc(graph))
    n_edge = sum(len(v) for v in graph.values())
    n_rule, n_atom = len(program), count_atoms(program)
    src = codegen(n, W)

    plan = [
        (0, "Input — Datalog program", state0,
         n_rule, n_atom, 0, 0, f"{n_rule} rules, chưa biến đổi"),
        (1, "Find recursive SCCs", state1,
         n_rule, n_atom, 0, 0, f"{len(graph)} quan hệ, {n_edge} cạnh phụ thuộc"),
        (2, "Check T-stratification", state2,
         n_rule, n_atom, 0, 0, f"{n_scc} nhóm, phân tầng được"),
        (3, "Temporalization", state3,
         n_rule, n_atom, n + 1, n + 1, f"{n + 1} versions, mỗi version một tuple (i, s)"),
        (4, "Scheduling", state4,
         n_rule, n_atom, n + 1, n + 1, "1 vòng lặp, vẫn giữ đủ versions"),
        ("5a", "Subsumption — drop time column", state5a,
         n_rule, n_atom, n + 1, n + 1, "mỗi tuple từ 2 thành phần còn 1"),
        ("5b", "Temporal elimination — drop versions", state5b,
         n_rule, n_atom, 2, 2, f"từ {n + 1} versions xuống 2"),
        (6, "Code generation", state6,
         0, 0, 0, 0,
         f"mã Julia {len(src.encode('utf-8'))} byte, {src.count(chr(10)) + 1} dòng"),
    ]

    rows = []
    for step, name, build, nr, na, nv, nrow, note in plan:
        cur, peak, blocks = footprint(build)
        rows.append({
            "step": step, "name": name, "rules": nr, "atoms": na,
            "versions": nv, "rows": nrow,
            "cur_kb": round(max(cur - base_kb, 0.0), 2),
            "peak_kb": round(max(peak - base_kb, 0.0), 2),
            "blocks": blocks - base_blocks,
            "note": note,
        })

    return rows, src


# ============================================================
# Phần B — bộ nhớ dữ liệu lúc chạy
#
# Quy ước của probe(t, facts, containers), đo tại mốc lấy mẫu:
#   facts       số bộ đang giữ (get từ len() trên chính cấu trúc dữ liệu)
#   containers  số đối tượng chứa (set/dict) đang giữ
# Cả hai là số đang giữ tại thời điểm đó, không phải đỉnh, không phải cộng dồn.
# Riêng naive còn giữ thêm bản sao `new` trong lúc chạy vòng, nên đỉnh bộ nhớ
# của nó cao hơn số ghi ở đây — thấy được qua cột peak_kb.
# ============================================================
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
            # mỗi phiên bản đúng một tuple: facts = số phiên bản
            # containers = dict versions + một set cho mỗi phiên bản
            probe(t, len(versions), 1 + len(versions))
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
            # mỗi phiên bản một giá trị: facts = số phiên bản, chỉ một dict
            probe(t, len(versions), 1)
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
            # hai biến vô hướng, không có container
            probe(t, 2, 0)
    return winsum_new


def naive(vec, n, probe=None, every=1):
    winsum = {(0, 0.0)}
    for t in range(n):
        new = set(winsum)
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
            # sau khi gán, chỉ còn một set; bản sao `new` đã trùng đối tượng
            probe(t, len(winsum), 1)
    return max(winsum)[1]


VARIANTS = [
    ("naive", "Naive", naive),
    ("unopt", "2. TempoDL unopt", tempodl_unopt),
    ("sub", "3. Subsumption", tempodl_sub),
    ("elim", "4. Sub+Elim", tempodl_elim),
]


def run_logged(fn, vec, n, every=1):
    """Chạy fn, ghi lại bộ nhớ tại mỗi mẫu vào mảng cấp phát trước."""
    cap = n // every + 2
    log_t = array("q", [0]) * cap
    log_facts = array("q", [0]) * cap
    log_cont = array("q", [0]) * cap
    log_cur = array("d", [0.0]) * cap
    log_peak = array("d", [0.0]) * cap
    log_blk = array("q", [0]) * cap
    count = [0]

    tracemalloc.start()

    def probe(t, facts, containers):
        k = count[0]
        if k >= cap:
            return
        cur, peak = tracemalloc.get_traced_memory()
        log_t[k] = t
        log_facts[k] = facts
        log_cont[k] = containers
        log_cur[k] = cur / 1024
        log_peak[k] = peak / 1024
        log_blk[k] = sys.getallocatedblocks()
        count[0] = k + 1

    result = fn(vec, n, probe, every)
    _, peak_all = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "result": result, "count": count[0], "peak_kb": peak_all / 1024,
        "t": log_t, "facts": log_facts, "containers": log_cont,
        "cur_kb": log_cur, "peak_kb_series": log_peak, "blocks": log_blk,
    }


# ============================================================
# In kết quả
# ============================================================
def vi(x) -> str:
    return f"{x:,}".replace(",", ".")


def print_phases(rows):
    print("\n" + "=" * 110)
    print("A. BỘ NHỚ PHÍA BỘ BIÊN DỊCH — MÔ HÌNH PYTHON, ĐO SAU MỖI BƯỚC")
    print("   KB là chi phí mô hình Python, chỉ so sánh được giữa các bước trong bảng này;")
    print("   không phải chi phí của Temporel. Cột rules / atoms / versions / rows là số đếm chính xác.")
    print("=" * 110)
    print(f"{'step':<5}{'name':<40}{'rules':>7}{'atoms':>7}{'versions':>10}{'rows':>7}"
          f"{'cur KB':>10}{'peak KB':>10}")
    print("-" * 110)
    for r in rows:
        print(f"{r['step']:<5}{r['name']:<40}{r['rules'] or '—':>7}{r['atoms'] or '—':>7}"
              f"{r['versions'] or '—':>10}{r['rows'] or '—':>7}"
              f"{r['cur_kb']:>7.1f} KB{r['peak_kb']:>7.1f} KB")
    print("-" * 110)
    for r in rows:
        if r["note"]:
            print(f"  step {r['step']}: {r['note']}")


def print_runtime(n, results):
    print("\n" + "=" * 110)
    print(f"B. BỘ NHỚ DỮ LIỆU LÚC CHẠY — n = {vi(n)}")
    print("=" * 110)
    print(f"{'variant':<20}{'samples':>9}{'peak KB':>11}{'blocks':>9}{'result':>12}")
    print("-" * 110)
    for key, label, _ in VARIANTS:
        r = results.get(key)
        if r is None:
            print(f"{label:<20}{'skipped':>9}")
            continue
        peak_blocks = max(r["blocks"][i] for i in range(r["count"])) if r["count"] else 0
        print(f"{label:<20}{r['count']:>9}{r['peak_kb']:>8.1f} KB"
              f"{peak_blocks:>9}{r['result']:>12.3f}")
    print("-" * 110)


def write_csvs(phase_rows, n, results, every):
    with open(PHASES_OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["step", "name", "rules", "atoms",
                                          "versions", "rows", "cur_kb",
                                          "peak_kb", "blocks", "note"])
        w.writeheader()
        w.writerows(phase_rows)

    with open(RUNTIME_OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["variant", "t", "facts", "containers",
                    "current_kb", "peak_kb", "blocks"])
        for key, label, _ in VARIANTS:
            r = results.get(key)
            if r is None:
                continue
            for i in range(r["count"]):
                w.writerow([label, r["t"][i], r["facts"][i], r["containers"][i],
                            round(r["cur_kb"][i], 3), round(r["peak_kb_series"][i], 3),
                            r["blocks"][i]])

    print(f"\nđã ghi: {os.path.basename(PHASES_OUT)}, {os.path.basename(RUNTIME_OUT)}")


def print_conclusion(n, results):
    """In kết luận dựa trên facts/containers (tất định) và peak (chỉ để tham khảo)."""

    def last(key, field):
        r = results.get(key)
        if not r or r["count"] == 0:
            return "—"
        return vi(r[field][r["count"] - 1])

    def most(key, field):
        r = results.get(key)
        if not r or r["count"] == 0:
            return "—"
        return vi(max(r[field][i] for i in range(r["count"])))

    def kb(key):
        r = results.get(key)
        return f"{r['peak_kb']:.1f} KB" if r else "—"

    print("\n" + "=" * 110)
    print("KẾT LUẬN")
    print("=" * 110)
    print(f"  Naive            : {last('naive', 'facts')} tuple, "
          f"{most('naive', 'containers')} set, peak {kb('naive')}")
    print(f"  Temporalization  : {last('unopt', 'facts')} versions, "
          f"{most('unopt', 'containers')} containers, peak {kb('unopt')}")
    print(f"  Subsumption      : {last('sub', 'facts')} versions, "
          f"{most('sub', 'containers')} container, peak {kb('sub')}")
    print(f"  Temporal elim.   : {last('elim', 'facts')} giá trị, "
          f"{most('elim', 'containers')} container, peak {kb('elim')}")
    print()
    print("  Bộ nhớ tăng ở bước tách mốc, giảm ở bước tối ưu.")
    print("  facts và containers là số đếm cấu trúc; peak KB dao động giữa các lần chạy.")


class Tee:
    """Ghi đồng thời ra console và tệp log."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for st in self.streams:
            st.write(text)

    def flush(self):
        for st in self.streams:
            st.flush()


def main() -> int:
    ap = argparse.ArgumentParser(description="Ghi log bộ nhớ cả 6 bước Temporel")
    ap.add_argument("--csv", default=DEFAULT_CSV, help="đường dẫn vec.csv")
    ap.add_argument("--n", type=int, default=None, help="dùng dữ liệu ngẫu nhiên n phần tử")
    ap.add_argument("--every", type=int, default=1, help="lấy mẫu mỗi bao nhiêu vòng")
    ap.add_argument("--with-naive", action="store_true", help="chạy cả bản naive")
    ap.add_argument("--naive-max", type=int, default=2000,
                    help="bỏ qua naive nếu n lớn hơn ngưỡng này")
    args = ap.parse_args()

    if args.n is None:
        vec, n = load_vec(args.csv)
        source = os.path.basename(args.csv)
    else:
        vec, n = gen_vec(args.n), args.n
        source = f"ngẫu nhiên, n = {vi(args.n)}"

    log = open(LOG_OUT, "w", encoding="utf-8")
    console = sys.stdout
    sys.stdout = Tee(console, log)
    try:
        run_naive = args.with_naive or n <= args.naive_max
        n_samples = (n + args.every - 1) // args.every
        print(f"thời gian : {time.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"python    : {sys.version.split()[0]}")
        print(f"nền tảng  : {platform.platform()}")
        print(f"dữ liệu   : {source} · n = {vi(n)} · W = {W}")
        print(f"lấy mẫu   : every = {args.every} → {vi(n_samples)} mẫu mỗi biến thể")
        print(f"naive     : {'chạy' if run_naive else 'bỏ qua'}"
              f" — n = {vi(n)} {'≤' if n <= args.naive_max else '>'} --naive-max = {vi(args.naive_max)}")

        phase_rows, src = measure_compiler(n)
        print_phases(phase_rows)

        results = {}
        for key, _, fn in VARIANTS:
            if key == "naive" and not run_naive:
                continue
            results[key] = run_logged(fn, vec, n, args.every)

        print_runtime(n, results)

        if len(results) > 1:                          # kiểm tra bốn biến thể cùng đáp số
            vals = {k: r["result"] for k, r in results.items()}
            first = next(iter(vals.values()))
            ok = all(abs(v - first) < 1e-9 * max(1.0, abs(first)) for v in vals.values())
            print(f"\nkiểm tra: bốn biến thể cho cùng đáp số — {ok}")
            if not ok:
                print("  " + ", ".join(f"{k} = {v:.6f}" for k, v in vals.items()))

        print(f"\nmã Julia sinh ra ở step 6: {len(src.encode('utf-8'))} byte, "
              f"{src.count(chr(10)) + 1} dòng")

        print_conclusion(n, results)

        write_csvs(phase_rows, n, results, args.every)
    finally:
        sys.stdout = console
        log.close()

    print(f"đã ghi log: {os.path.basename(LOG_OUT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
