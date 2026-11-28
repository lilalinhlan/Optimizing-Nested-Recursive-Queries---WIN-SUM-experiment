# WIN-SUM — thực nghiệm tối ưu truy vấn đệ quy lồng

Thực nghiệm tái hiện quy trình của bài báo *Optimizing Nested Recursive Queries*
(SIGMOD 2024) trên bài toán **WIN-SUM**: tính tổng cửa sổ trượt kích thước `W`
trên một vector.

Bốn cách cài đặt được so sánh trên cùng dữ liệu và cùng chương trình Datalog:

| Biến thể | Ý tưởng |
|---|---|
| `naive` | đánh giá thông thường: mỗi vòng quét lại toàn bộ quan hệ |
| `tempodl_unopt` | tách mỗi mốc thành một phiên bản, giữ mọi phiên bản |
| `tempodl_sub` | thêm subsumption: bỏ cột thời gian |
| `tempodl_sub_elim` | thêm temporal elimination: chỉ giữ hai ô nhớ |

## Cấu trúc

```
data/vec.csv                  dữ liệu vào (n = 512, a ∈ 1…10)
src/winsum_experiment.py      bốn biến thể; đếm tuples, reads; đo thời gian
src/track_temporel_full.py    đo bộ nhớ hai phía: biên dịch (8 trạng thái) và runtime
src/track_memory_winsum.py    log bộ nhớ từng vòng + biểu đồ
results/                      các tệp do ba script trên sinh ra
docs/temporel_winsum_explainer.html   giải thích sáu bước của quy trình
```

## Chạy

```powershell
pip install -r requirements.txt

python src/winsum_experiment.py --csv                  # n = 512 trên data/vec.csv
python src/winsum_experiment.py --sizes 500 2000 8000  # dữ liệu sinh, xem reads theo n
python src/track_temporel_full.py                      # ghi 3 tệp trong results/
python src/track_memory_winsum.py                      # ghi log + biểu đồ trong results/
```

`temporel_phases.csv`, `winsum_runtime_memory.csv`, `winsum_memory_log.csv`,
`winsum_memory.png`, `track_temporel_full.log` đều do script sinh lại được.

## Kết quả chính

n = 512, W = 30, dữ liệu `data/vec.csv`:

| Cách cài đặt | tuples | reads | thời gian (s) | đáp số |
|---|---:|---:|---:|---:|
| `naive` | 513 | 131.328 | 0,0478 | 165 |
| `tempodl_unopt` | 513 | 512 | 0,0004 | 165 |
| `tempodl_sub` | 513 | 512 | 0,0001 | 165 |
| `tempodl_sub_elim` | 513 | 512 | 0,0001 | 165 |

reads theo n (dữ liệu sinh):

| n | `naive` | ba bản Temporel |
|---:|---:|---:|
| 500 | 125.250 | 500 |
| 2.000 | 2.001.000 | 2.000 |
| 8.000 | 32.004.000 | 8.000 |

Bộ nhớ runtime (`results/winsum_runtime_memory.csv`):

| Cách cài đặt | facts | containers | peak |
|---|---:|---:|---:|
| `naive` | 513 | 1 | 100,5 KB |
| `tempodl_unopt` | 513 | 514 | 149,3 KB |
| `tempodl_sub` | 513 | 1 | 33,0 KB |
| `tempodl_sub_elim` | **2** | **0** | **0,2 KB** |

## Đọc số liệu

- `reads` là số lượt đọc quan hệ, không phải thời gian. `naive` đọc lại cả bảng
  mỗi vòng nên `n(n+1)/2`; ba bản Temporel đọc một tuple mỗi vòng nên `reads = n`.
- Số tuple sinh ra giống nhau ở cả bốn cách (`n + 1`); khác biệt nằm ở số lượt đọc
  và lượng dữ liệu phải giữ cùng lúc.
- `peak` dao động giữa các lần chạy; `facts` và `containers` là số đếm cấu trúc nên
  lặp lại được.
- Bộ nhớ phía biên dịch là mô hình bằng Python, không phải số đo của công cụ Temporel
  (mã nguồn Temporel không được công bố).

## Phạm vi và hạn chế

- file dữ liệu vec.csv chỉ có một mức `n = 512`; ba mức còn lại dùng dữ liệu sinh
  (`gen_vec`, số thực ngẫu nhiên).
- Chỉ một bài toán, một chiều, `W = 30`; chưa thử dữ liệu nhiều chiều, hay dữ liệu thực tế
- Mã thực thi do nhóm viết lại bằng Python; không dùng mã do Temporel sinh.
