# Báo cáo Day 24 · Track 3 · Nguyễn Thành Danh · 2A202603493

Fork: https://github.com/thdanhnguyen/K5-L3A-Track3-Day24-NguyenThanhDanh-2A202603493-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit sau khi commit dự đoán>

Dự đoán dựa trên cấu hình `RetryPolicy(max_attempts=3)` trong `src/student_agent/resilience.py` và tổng số request quan sát ở lần chạy `--note "dev"` là `N = 473` request trên 100 case (trung bình ~4,73 request/case):

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503; cả 473 request thành công ngay lần gọi đầu tiên nên không có retry và không có case fallback. |
| `fault=0.05` | `~25` (khoảng 15–35) | `0` (tối đa `1`) | Xác suất mỗi lần gọi lỗi 503 là $p = 0{,}05$. Số retry kỳ vọng là $N \times (p + p^2) = 473 \times (0{,}05 + 0{,}0025) \approx 24{,}8$. Một request chỉ cạn 3 lần thử với xác suất $p^3 = 0{,}000125$, nên kỳ vọng số request thất bại hoàn toàn là $473 \times 0{,}000125 \approx 0{,}06$ (gần như 0 case fallback). |
| `fault=0.2` | `~114` (khoảng 95–135) | `~4` (khoảng 2–6) | Với $p = 0{,}2$, số retry kỳ vọng là $N \times (0{,}2 + 0{,}2^2) = 473 \times 0{,}24 \approx 113{,}5$. Xác suất một request lỗi cả 3 lần thử là $0{,}2^3 = 0{,}008$, nên kỳ vọng có khoảng $473 \times 0{,}008 \approx 3{,}78$ request cạn retry; với ~4,73 request/case và một case lỗi ngay khi một tool thiết yếu cạn retry, dự đoán khoảng 3–4 case rơi về fallback `insufficient_evidence`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
