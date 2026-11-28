"""
Thực nghiệm WIN-SUM theo 4 bước của bài báo Temporel (Shaikhha et al., SIGMOD 2024).

Bài toán FreeDatalog (Hình 8c, nửa trên):
    winsum(i, a)   :- i = 0, a = 0.
    winsum(i+1, s) :- i>=0, i<W, winsum(i,a'), vec(i+1,a), s = a + a'.
    winsum(i+1, s) :- i>=W, winsum(i,a'), vec(i+1,a1), vec(i-W+1,a2), s = a' + a1 - a2.
    query(s)       :- winsum(last, s).

Bốn biến thể cài đặt:
    2. TempoDL chưa tối ưu : giữ mọi phiên bản winsum{t}, mỗi dòng mang cả cột thời gian i
    3. Subsumption         : bỏ cột i, luật := thay cho +=, nhưng vẫn giữ mọi phiên bản winsum{t}
    4. Sub + Temp. Elim.   : chỉ còn hai ô nhớ winsum (cũ) và winsum' (mới)
Bước 1 (FreeDatalog) là đặc tả, không có gì để chạy; bước "naïve" (tính lại từ đầu mỗi vòng)
được thêm vào để đối chiếu với Hình 9.

Cách chạy:
    python winsum_experiment.py                       # cả hai: vec.csv (N = 512) + các mức sinh
    python winsum_experiment.py --csv                 # chỉ vec.csv, tìm ở đường dẫn mặc định
    python winsum_experiment.py --csv duong/dan/vec.csv
    python winsum_experiment.py --sizes 2000 8000     # chỉ dữ liệu sinh, các mức chỉ định
    python winsum_experiment.py vec.csv               # tương thích: tham số vị trí

Chế độ vec.csv chạy đúng một mức N = 512 với dữ liệu thật (số nguyên 1..10), không sinh dữ liệu.
Chế độ dữ liệu sinh dùng gen_vec (số thực ngẫu nhiên), chạy các mức trong DEFAULT_SIZES
và bỏ qua naive khi N > 8000.

Tệp chỉ in bảng số, không vẽ biểu đồ: chênh lệch giữa các biến thể quá lớn nên biểu đồ
không đọc được.

Mỗi dòng in năm cột: N, số tuple sinh ra (tuples), số lượt đọc (reads), thời gian, kết quả.
`reads` là đại lượng chính vì không phụ thuộc máy: naive đọc lại toàn bộ bảng mỗi vòng
nên n(n+1)/2; ba bản Temporel đọc mỗi tuple đúng một lần nên bằng n.
Cả bốn cách đều sinh n + 1 tuple, nên khác biệt không nằm ở số tuple mà ở số lượt đọc.
Thời gian chỉ để kiểm tra chênh lệch reads có chuyển thành chênh lệch thật hay không.
Đo bộ nhớ không nằm trong tệp này: xem track_temporel_full.py,
vì tracemalloc phải lấy mẫu trong vòng lặp và sẽ làm nhiễu phép đo thời gian.
"""
import os, random, sys, time

sys.stdout.reconfigure(encoding="utf-8")

W = 30                       # kích thước cửa sổ, giống bài báo
NAIVE_LIMIT = 8_000          # naive là O(n^2), bỏ qua khi N vượt ngưỡng này

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_CSV = os.path.join(ROOT, "data", "vec.csv")
DEFAULT_SIZES = [2_000, 8_000, 32_000, 128_000, 512_000]


def gen_vec(n, seed=0):
    random.seed(seed)
    return [random.random() for _ in range(n + 1)]   # vec(0..n)


def load_vec(path):
    """Đọc vec.csv có cột i,a (i bắt đầu từ 1). Trả về list với vec[0] = 0 (không dùng)."""
    import csv
    data = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            data[int(row["i"])] = float(row["a"])
    n = max(data)
    return [0.0] + [data[i] for i in range(1, n + 1)], n


def naive(vec, n):
    """Đánh giá ngây thơ: mỗi vòng áp dụng lại luật lên TOÀN BỘ bảng winsum.

    Trả về (winsum(n), reads). Mỗi vòng quét lại mọi tuple đã có,
    nên reads = 1 + 2 + … + n = n(n+1)/2.
    """
    winsum = {(0, 0.0)}
    visits = 0
    for _ in range(n):
        new = set(winsum)
        for (i, a) in winsum:                       # quét lại mọi dòng đã có
            visits += 1
            if i >= n:
                continue
            if i < W:
                new.add((i + 1, a + vec[i + 1]))
            else:
                new.add((i + 1, a + vec[i + 1] - vec[i - W + 1]))
        if new == winsum:
            break
        winsum = new
    return max(winsum)[1], visits


def tempodl_unopt(vec, n):
    """Bước 2: phân tầng thời gian, giữ mọi phiên bản, dòng mang cột i, luật +=.

    Trả về (winsum(n), reads). Mỗi vòng chỉ đọc phiên bản t, mà phiên bản t
    có đúng một tuple, nên reads = n.
    """
    versions = {0: {(0, 0.0)}}                       # winsum{0}
    visits = 0
    for t in range(n):
        versions[t + 1] = set()                      # winsum{t+1}
        for (i, a) in versions[t]:                   # chỉ đọc phiên bản t
            visits += 1
            if i < W:
                versions[t + 1].add((i + 1, a + vec[i + 1]))
            else:
                versions[t + 1].add((i + 1, a + vec[i + 1] - vec[i - W + 1]))
    (i, s), = versions[n]                            # winsum{last}
    return s, visits


def tempodl_sub(vec, n):
    """Bước 3: subsumption – bỏ cột i (ngầm qua t), luật :=, vẫn giữ mọi phiên bản.

    Trả về (winsum(n), reads). Mỗi vòng đọc một giá trị trạng thái
    nên reads = n.
    """
    versions = {0: 0.0}                              # winsum{0}(s)
    visits = 0
    for t in range(n):
        a = versions[t]
        visits += 1
        if t < W:
            versions[t + 1] = a + vec[t + 1]
        else:
            versions[t + 1] = a + vec[t + 1] - vec[t - W + 1]
    return versions[n], visits


def tempodl_sub_elim(vec, n):
    """Bước 4: subsumption + temporal elimination – chỉ winsum và winsum'.

    Trả về (winsum(n), reads). Mỗi vòng đọc một giá trị trạng thái
    nên reads = n.
    """
    winsum_new = 0.0                                 # winsum'
    visits = 0
    for t in range(n):
        winsum = winsum_new                          # winsum := winsum'
        visits += 1
        if t < W:
            winsum_new = winsum + vec[t + 1]
        else:
            winsum_new = winsum + vec[t + 1] - vec[t - W + 1]
    return winsum_new, visits


def measure(fn, vec, n):
    t0 = time.perf_counter()
    r, visits = fn(vec, n)
    return r, visits, time.perf_counter() - t0


VARIANTS = [
    ("Naive", naive, NAIVE_LIMIT),   # O(n^2): bỏ qua khi N > NAIVE_LIMIT
    ("2. TempoDL unopt", tempodl_unopt, None),
    ("3. Subsumption", tempodl_sub, None),
    ("4. Sub+Elim", tempodl_sub_elim, None),
]


def run_suite(sizes, make_vec):
    """Chạy bốn biến thể cho từng N trong `sizes`; `make_vec(n)` trả về vector tương ứng."""
    counts = {name: {} for name, _, _ in VARIANTS}     # reads theo từng N
    values = {}                                       # giá trị cuối cùng của mỗi biến thể
    print(f"{'N':>8} | {'variant':<18} | {'tuples':>8} | {'reads':>10} | {'time (s)':>10} | result")
    for n in sizes:
        vec = make_vec(n)
        base = None
        tuples = n + 1                                # cả bốn cách đều sinh n + 1 tuple
        for name, fn, limit in VARIANTS:
            if limit and n > limit:
                print(f"{n:>8} | {name:<18} | {'skipped':>8} | {'skipped':>10} | {'skipped':>10} |")
                continue
            r, visits, dt = measure(fn, vec, n)
            if base is None:
                base = r
            assert abs(r - base) < 1e-6 * max(1, abs(base)), "kết quả khác nhau!"
            counts[name][n] = visits
            values[name] = r
            print(f"{n:>8} | {name:<18} | {tuples:>8,} | {visits:>10,} | {dt:>10.4f} | {r:.6f}")
        print("-" * 82)

    if len(sizes) > 1:                                # bảng gọn cho cả dãy N
        print()
        print("reads THEO N")
        print(f"{'N':>10} | " + " | ".join(f"{name:>18}" for name, _, _ in VARIANTS))
        for n in sizes:
            cells = []
            for name, _, limit in VARIANTS:
                if limit and n > limit:
                    cells.append(f"{'skipped':>18}")
                else:
                    cells.append(f"{counts[name].get(n, 0):>18,}")
            print(f"{n:>10,} | " + " | ".join(cells))
        print()
        print("Cả bốn cách đều sinh n + 1 tuple, nên cột tuples giống nhau.")
        print("Khác biệt nằm ở reads: naive đọc lại toàn bộ bảng mỗi vòng nên n(n+1)/2;")
        print("ba bản Temporel đọc mỗi tuple đúng một lần nên reads = n.")
        print()

    return values


def is_int_token(text):
    t = text.replace("_", "")
    return t.isdigit()


def parse_args(argv):
    """Trả về (dùng_chế_độ_csv, csv_path, sizes).

    Không có tham số thì chạy cả hai chế độ. Có tham số thì chỉ chạy chế độ được chỉ định.
    """
    csv_path, sizes = None, []
    args = list(argv)
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--csv":
            csv_path = args[i + 1] if i + 1 < len(args) else DEFAULT_CSV
            i += 2 if i + 1 < len(args) else 1
        elif a == "--sizes":
            i += 1
            while i < len(args) and is_int_token(args[i]):
                sizes.append(int(args[i].replace("_", "")))
                i += 1
        elif a.endswith(".csv"):
            csv_path = a
            i += 1
        elif is_int_token(a):
            sizes.append(int(a.replace("_", "")))
            i += 1
        else:
            raise SystemExit(f"tham số không hiểu: {a}")

    if csv_path is None and not sizes:                # không tham số: chạy cả hai
        return True, DEFAULT_CSV, list(DEFAULT_SIZES)
    return csv_path is not None, csv_path, sizes


if __name__ == "__main__":
    use_csv, csv_path, sizes = parse_args(sys.argv[1:])

    if use_csv:
        if not os.path.exists(csv_path):
            print(f"Không thấy {csv_path}; bỏ qua chế độ vec.csv.")
        else:
            vec_fixed, n_fixed = load_vec(csv_path)
            print("=" * 68)
            print(f"CHẾ ĐỘ vec.csv — {csv_path}")
            print(f"  n = {n_fixed}, W = {W}, tổng vector = {sum(vec_fixed):.0f}")
            print("=" * 68)
            values = run_suite([n_fixed], lambda n: vec_fixed)
            # Kiểm tra độc lập với cả bốn biến thể: winsum(n) = tổng min(n, W) phần tử cuối.
            expected = sum(vec_fixed[max(1, n_fixed - W + 1):n_fixed + 1])
            got = values["4. Sub+Elim"]
            print(f"  kiểm tra cửa sổ cuối: tổng {min(n_fixed, W)} phần tử = {expected:.0f}"
                  f" | Sub+Elim = {got:.0f} | khớp: {abs(got - expected) < 1e-6}")
            print()

    if sizes:
        print("=" * 68)
        print("CHẾ ĐỘ DỮ LIỆU SINH — gen_vec, số thực ngẫu nhiên")
        print("=" * 68)
        run_suite(sizes, gen_vec)
