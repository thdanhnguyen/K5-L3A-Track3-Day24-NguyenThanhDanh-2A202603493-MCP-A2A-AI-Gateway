# Báo cáo Day 24 · Track 3 · Nguyễn Thành Danh · 2A202603493

Fork: https://github.com/thdanhnguyen/K5-L3A-Track3-Day24-NguyenThanhDanh-2A202603493-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `3acb569`

Dự đoán dựa trên cấu hình `RetryPolicy(max_attempts=3)` trong `src/student_agent/resilience.py` và tổng số request quan sát ở lần chạy `--note "dev"` là `N = 473` request trên 100 case (trung bình ~4,73 request/case):

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503; cả 473 request thành công ngay lần gọi đầu tiên nên không có retry và không có case fallback. |
| `fault=0.05` | `~25` (khoảng 15–35) | `0` (tối đa `1`) | Xác suất mỗi lần gọi lỗi 503 là $p = 0{,}05$. Số retry kỳ vọng là $N \times (p + p^2) = 473 \times (0{,}05 + 0{,}0025) \approx 24{,}8$. Một request chỉ cạn 3 lần thử với xác suất $p^3 = 0{,}000125$, nên kỳ vọng số request thất bại hoàn toàn là $473 \times 0{,}000125 \approx 0{,}06$ (gần như 0 case fallback). |
| `fault=0.2` | `~114` (khoảng 95–135) | `~4` (khoảng 2–6) | Với $p = 0{,}2$, số retry kỳ vọng là $N \times (0{,}2 + 0{,}2^2) = 473 \times 0{,}24 \approx 113{,}5$. Xác suất một request lỗi cả 3 lần thử là $0{,}2^3 = 0{,}008$, nên kỳ vọng có khoảng $473 \times 0{,}008 \approx 3{,}78$ request cạn retry; với ~4,73 request/case và một case lỗi ngay khi một tool thiết yếu cạn retry, dự đoán khoảng 3–4 case rơi về fallback `insufficient_evidence`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- Ở điều kiện `fault=0`: thực tế `retries = 0`, `fallback_cases = 0` trên `473` request — **khớp hoàn toàn** dự đoán.
- Ở điều kiện `fault=0.05`: thực tế `retries = 33`, `fallback_cases = 0` trên `473` request — nằm trong khoảng dự đoán (`15–35` retry, `0` fallback), cao hơn giá trị kỳ vọng `24,8` một chút do biến động ngẫu nhiên (độ lệch chuẩn xấp xỉ $\sqrt{473 \times 0{,}05} \approx 4{,}9$).
- Ở điều kiện `fault=0.2`: thực tế `retries = 98`, `fallback_cases = 4` trên `468` request — `fallback_cases = 4` khớp chính xác dự đoán `~4`, còn `retries = 98` thấp hơn kỳ vọng `113,5` khoảng `15,5` retry do hai nguyên nhân: (1) phương sai ngẫu nhiên của quá trình Bernoulli ở mức `fault=0.2`, và (2) khi 3 case (`L3A_MOCK_001`, `L3A_MOCK_004`, `L3A_MOCK_074`) bị `GatewayError` sớm ở bước `get_payments`/`get_refunds`, các bước gọi tool tiếp theo của 3 case đó bị ngắt, làm tổng `requests` giảm từ `473` (ở `fault=0`) xuống `468` (ở `fault=0.2`), giảm bớt số cơ hội phát sinh retry ở các bước sau.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`, `fallback_cases`).
*(Ghi chú về `results/runs.csv`: ở lần chạy `fault=0.05` đầu tiên lúc `06:01:26Z`, tiến trình con Python của lần chạy `fault=0` trước đó vẫn còn giữ cổng 8001 nên `retries=0`; sau khi dọn sạch tiến trình cũ trên cổng 8001, thí nghiệm `fault=0.05` được chạy lại đúng điều kiện lúc `06:05:39Z` với `retries=33`. Bảng dưới lấy đúng dòng đo khi server chạy ở từng `--fault-rate` tương ứng.)*

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `e500b69c477c` | `473` | `473` | `0` | `0` | `0` |
| `fault=0.05` | `e500b69c477c` | `473` | `506` | `33` | `0` | `0` |
| `fault=0.2` | `e500b69c477c` | `468` | `566` | `98` | `4` | `4` |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- **Retry che được lỗi tới mức `fault` nào?** Với `max_attempts=3`, retry che phủ **100% lỗi tạm thời** ở `fault=0` (`retries=0`, `failures=0`, `fallback_cases=0` trên `473` requests) và ở `fault=0.05` (`retries=33`, `failures=0`, `fallback_cases=0` trên `473` requests). Khi tăng lên `fault=0.2`, tỷ lệ vượt quá `max_attempts=3` ($0{,}2^3 = 0{,}008$/request) bắt đầu lộ rõ: dù đã thực hiện `retries=98`, vẫn có `failures=4` và `fallback_cases=4` trên tổng `468` requests (4% số case).
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?** Ở `ResilientGateway`, mỗi logical `requests` chỉ cộng thêm 1 khi `gateway.call()` được agent gọi, còn `server_calls` đếm tổng số lần thực sự gửi lên server (kể cả các lần thử lại). Khi không có cache hit (`cache_hits=0`), ta có đẳng thức `server_calls = requests + retries`:
  - Tại `fault=0`: `server_calls (473) - requests (473) = 0` (`retries = 0`).
  - Tại `fault=0.05`: `server_calls (506) - requests (473) = 33` đúng bằng `retries = 33` (tăng thêm **+6,98%** số lượt gọi server so với điều kiện `fault=0`).
  - Tại `fault=0.2`: `server_calls (566) - requests (468) = 98` đúng bằng `retries = 98` (tăng thêm **+20,94%** lượt gọi server trên mỗi logical request ở `fault=0.2`).
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?** Có 4 case rơi vào fallback ở `fault=0.2` (tất cả đều do `503 service unavailable, try again` sau 3 lần thử):
  - `L3A_MOCK_001` (lỗi ở `get_payments`): Ở lần chạy sạch `fault=0` (`final`), case này có kết luận `canceled_order_paid`, `case_status=action_required`, `confidence=0.95`, hoàn `56.47 BRL`; khi fallback ở `fault=0.2`, output bị hạ về `insufficient_evidence`, `needs_investigation`, `confidence=0.2`, hoàn `0 BRL`.
  - `L3A_MOCK_004` (lỗi ở `get_refunds`): Ở `fault=0`, kết luận là `refund_pending`, `no_action`, `confidence=0.95`, hoàn `0 BRL`; khi fallback ở `fault=0.2`, bị chuyển thành `insufficient_evidence` / `needs_investigation` (`confidence=0.2`).
  - `L3A_MOCK_074` (lỗi ở `get_payments`): Ở `fault=0`, kết luận là `canceled_order_paid`, `action_required`, `confidence=0.95`, hoàn `185.22 BRL`; khi fallback ở `fault=0.2`, mất kết luận hoàn tiền và bị hạ về `insufficient_evidence` (`confidence=0.2`, `0 BRL`).
  - `L3A_MOCK_078` (lỗi ở `get_policy`): Ở `fault=0`, kết luận là `unavailable_order_paid`, `action_required`, `confidence=0.95`, hoàn `80.19 BRL`; khi fallback ở `fault=0.2`, dù đã có dữ liệu order/payment nhưng `policy-agent` gọi `gateway.call("get_policy", ...)` bị cạn retry nên toàn bộ case vẫn rơi về `insufficient_evidence` (`confidence=0.2`, `0 BRL`). Điều này cho thấy việc dùng `gateway.try_call(...)` ở các bước phụ (như `get_policy`) có thể giúp giữ lại kết luận hạ cấp có evidence thay vì mất trắng toàn case.

## 2. Naive so với resilient (`day24 simulate`)

Kết quả chạy `day24 simulate` (môi trường giả lập offline, không cần mạng):

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- **Kịch bản crash do lỗi tạm thời (`server_503_twice`)**: Phiên bản `naive` gọi thẳng MCP client không có retry nên crash ngay ở lần gọi đầu tiên (`calls=1`, `CRASH: RuntimeError: MCP tool get_order failed: 503 service unavailable`). Trong `src/student_agent/resilience.py`, hàm `classify()` nhận diện chuỗi `"503"` / `"unavailable"` trong `TRANSIENT_MARKERS` thành `ErrorKind.TRANSIENT`, sau đó `_call_with_retry()` thực hiện thử lại tối đa `RetryPolicy.max_attempts=3` lần với thời gian chờ exponential backoff + jitter (`RetryPolicy.delay()`), giúp kịch bản vượt qua 2 lần lỗi 503 liên tiếp và thành công ở lần thử thứ 3 (`OK`, `calls=4`, `retry=2`).
- **Kịch bản gọi trùng (`duplicate_calls`)**: Phiên bản `naive` gửi cả `5` lần gọi trùng lên server (`calls=5`). Cơ chế `idempotency_key(case_id, tool_name, arguments)` kết hợp cache kết quả `self._results` và gộp các lời gọi đồng thời qua `self._inflight` trong `ResilientGateway.call()` giúp deduplicate `3` lời gọi thừa (`dedup=3`), giảm số lượt gọi thực tế xuống còn `calls=2` mà vẫn đảm bảo cách ly theo `case_id`.

## 3. Phân tích 3 case

Mỗi case trích từ dữ liệu chạy sạch lần cuối (`note=final`, `fault=0`).

### 3.1 Một case `insufficient_evidence`

- **Case ID**: `L3A_MOCK_007` (`order_id`: `17730abfa8d9d28e57620c6e99043790`).
- **Lời khách nói**: *"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"*
- **Luồng agent & tool**: `coordinator` giao việc `LOOKUP_ORDER` cho `order-agent`; `order-agent` gọi `get_order(case_id="L3A_MOCK_007", order_id="17730abfa8d9d28e57620c6e99043790")` và nhận được `{"order_id": "17730abfa8d9d28e57620c6e99043790", "found": false}` kèm `evidence_ref` là `ev_MOCK_ta5fto6dq4keDRX01z5a4Nxa5ZoK1BNF`. `order-agent` ghi `tool_result_consumed` và `handoff` với mã `ORDER_NOT_FOUND`.
- **Kết luận & lý do**: `primary_issue = "insufficient_evidence"`, `case_status = "needs_investigation"`, `confidence = 0.25`, `recommended_refund_brl = 0.0`, `affected_entities` để trống, `ranked_causes = [{"cause_code": "ORDER_NOT_FOUND", "rank": 1}]`, `resolution_actions = ["ESCALATE_TO_MANUAL_REVIEW"]`. Giá trị `found=false` là **bằng chứng của sự vắng mặt** do server cấp ref hợp lệ: hệ thống không được đoán đơn hàng hay tin lời khách nói "đã trả tiền", mà trích dẫn chính `ev_MOCK_ta5fto6dq4keDRX01z5a4Nxa5ZoK1BNF` để chuyển kiểm tra thủ công (`verifier` trả `PASS`).

### 3.2 Một case có `data_conflicts`

- **Case ID**: `L3A_MOCK_021` (`order_id`: `be8e82214fcaada34c6b645f54e20737`).
- **Lời khách nói**: *"Order be8e82214fcaada34c6b645f54e20737 arrived 22 days late. I want compensation."*
- **Luồng agent & tool**:
  1. `order-agent` gọi `get_order` (`ev_MOCK_Ntkyrqi5cVIzWew7ym8-1TYzzj7y5oiZ`) và `get_order_items` (`ev_MOCK_NalxRM7mp5VTSrlZdW-Y4VIfVAz8Ntp_`), thấy `order_delivered_customer_date = "2018-01-08 17:35:24"`, `order_estimated_delivery_date = "2017-12-18 00:00:00"`, item có `shipping_limit_date = "2017-12-04 03:31:44"` và `freight_value = 14.1`.
  2. `shipment-agent` gọi `get_shipment` (`ev_MOCK_bLkcnTRXPQYUf62GkFiRsvZrusYZF7yS`), nhận `shipment_id = "shp_e7b02ba14ca27a5b"`, `carrier_id = "carrier_loggi"`, `handed_to_carrier_at = "2017-11-29 18:59:01"`, `delivered_at = "2018-01-09 19:35:24"`.
  3. Coordinator phát hiện xung đột giữa `order.order_delivered_customer_date` (`2018-01-08 17:35:24`) và `shipment.delivered_at` (`2018-01-09 19:35:24`), giao `policy-agent` gọi `get_policy(topic="data_sources")` (`ev_MOCK_cmym6j41Fx3mEQ1idAZY8lHD-TEXTn_-`), nhận luật chọn `shipment` (`TRUST_CARRIER_TRACKING_POLICY`) và ghi vào `data_conflicts`.
  4. `policy-agent` gọi tiếp `get_policy(topic="late_delivery")` (`ev_MOCK_mvQxy-aQefT-axeXS0PvOXum0mbSRdma`).
- **Kết luận & lý do**: Theo ngày lịch của nguồn thẩm quyền `shipment` (`2018-01-09` > `2017-12-18`), đơn giao trễ (thực tế trễ 22 ngày so với hạn ước tính, khác 21 ngày nếu lấy theo bảng order). Vì `handed_to_carrier_at` (`2017-11-29 18:59:01`) sớm hơn `shipping_limit_date` (`2017-12-04 03:31:44`), seller giao đúng hạn nên lỗi thuộc hãng vận chuyển: `primary_issue = "late_delivery_logistics"`, `responsible_parties = [{"party_type": "logistics_provider", "party_id": "carrier_loggi"}]`, `recommended_refund_brl = 14.1` (bằng `freight_value`), `case_status = "action_required"`, `confidence = 0.9` (giảm nhẹ từ `0.95` do có xung đột nguồn dữ liệu).

### 3.3 Một case dễ nhầm hoặc cần lưu ý kỹ trong thiết kế

- **Case ID**: `L3A_MOCK_040` (`order_id`: `943625151a5d8d00da80e96a90930e03`).
- **Lời khách nói**: *"My order 943625151a5d8d00da80e96a90930e03 was canceled and I still haven't received my refund."*
- **Vì sao dễ làm sai**: Nếu kiểm tra `order.order_status == "canceled"` (`ev_MOCK_p1Hs7QkwGfzChcKzTQu92NUW3V-CD0q8`) và thấy `payment_value = 50.63` ở trạng thái `captured` (`ev_MOCK_2VZK2Cpm1QiW88XT-rs1Z9Q8b_nXDMLG`) rồi vội kết luận ngay `canceled_order_paid` để hoàn tiền, hệ thống sẽ **hoàn trùng tiền**. Hơn nữa, case này còn có một bản ghi vận chuyển `shp_14d1c617fb22314f` ở trạng thái `in_transit` (`ev_MOCK_nyuuWttDjgK32rxoEfZhtmnKzXAJ0rR8`), dễ gây nhiễu nếu ưu tiên nhánh giao hàng trước nhánh hoàn tiền.
- **Cách xử lý đúng và `evidence_ref`**: `refund-agent` gọi `get_refunds` (`ev_MOCK_ieJ_k0oHOaUE_1lI8q5zswCoxLHMxSQt`) và phát hiện đã có yêu cầu hoàn tiền `rf_a027384fabd067cc` với `status = "pending"` (`amount = 50.63`, `expected_by = "2018-03-07 10:10:26"`). `policy-agent` gọi `get_policy(topic="refund_sla")` (`ev_MOCK_NDHRGRL7jLsC4O9i52xt__4jBUEU9cwD`), áp dụng luật `pending_within_sla`. Nhờ thứ tự ưu tiên kiểm tra `refunds` (`failed` / `pending`) trước `canceled_order_paid`, kết luận đúng là `primary_issue = "refund_pending"`, `case_status = "no_action"`, `recommended_refund_brl = 0.0`, `confidence = 0.95`, `resolution_actions = ["INFORM_CUSTOMER_REFUND_ETA"]`. Để hoàn thiện hơn nữa ở môi trường thực tế, cần so sánh thêm `case["received_at"]` với `refund["expected_by"]` để phát hiện trường hợp `pending` nhưng đã quá hạn SLA (`processing_days = 15`).

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các bảng `refunds`, `duplicate_charge`, `payment_mismatch` và `data_conflicts` là dữ liệu tổng hợp tiêm vào dữ liệu Olist 2016–2018; do đó kết luận và tỷ lệ phân bổ 11 loại vấn đề (~9–10 case mỗi loại) chỉ phản ánh bộ kiểm thử của bài lab, không đại diện cho phân phối sự cố hay quy trình vận hành thực tế của một sàn TMĐT hiện đại. |
| Lời khiếu nại sinh từ mẫu câu | Bộ phân loại sơ bộ `_classify_complaint()` dựa trên từ khoá tiếng Anh có độ chính xác cao trên các mẫu câu sinh sẵn, nhưng sẽ dễ bỏ sót ý định nếu áp dụng cho tin nhắn khách hàng thật có đa ngôn ngữ, viết tắt, sai chính tả hoặc diễn đạt mơ hồ nhiều vấn đề cùng lúc. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Thí nghiệm độ bền chỉ mô phỏng lỗi HTTP `503` độc lập giữa các lần gọi (Bernoulli) trên localhost; ngoài thực tế, lỗi mạng thường xảy ra theo cụm tương quan (correlated outage, DNS/TCP drop kéo dài), khi đó cơ chế exponential backoff tối đa 3 lần với `max_delay=8s` có thể gây nghẽn dây chuyền hoặc tăng tỷ lệ fallback cao hơn mức `4%` đo được ở `fault=0.2`. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm số đánh giá mức độ khớp cấu trúc JSON, `primary_issue`, `recommended_refund_brl` và provenance của `evidence_ref` theo đáp án định trước; hệ thống chưa kiểm chứng được chất lượng giao tiếp thực tế với khách hàng (giọng văn phản hồi, mức độ hài lòng) hay các quyết định ngoại lệ đòi hỏi phán đoán nghiệp vụ của nhân viên CSKH. |

## 5. Ghi nhận hỗ trợ

- **Công cụ AI đã dùng**: Trợ lý AI Antigravity hỗ trợ đọc hiểu yêu cầu tài liệu, thiết kế và viết khung hàm `solve_case()` trong `src/student_agent/workflow.py`, chạy kiểm thử tự động các mốc thí nghiệm (`day24 run`, `day24 simulate`, `day24 verify`), và biên tập `ARCHITECTURE.md` cùng bản nháp báo cáo; toàn bộ logic nghiệp vụ và số liệu đo trong báo cáo đã được kiểm tra trực tiếp qua output chạy thực tế và file `results/runs.csv`.
- **Tài liệu đã đọc**: `README.md`, `CHECKPOINTS.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `contracts/schemas/l3a-output-v2.schema.json`, `contracts/schemas/trace-event-v1.schema.json`.
- **Trao đổi**: Làm việc độc lập theo hướng dẫn và tài liệu chính thức của khoá học.

## 6. Bonus (nếu làm)

Đã thực hiện **Bài 1 · MCP Apps (`case-review`)** trong thư mục `advanced/mcp_apps/` (không sửa `outputs/`, `traces/`, hay các file hạ tầng bị khóa):

- **Các tệp triển khai**:
  - `advanced/mcp_apps/server.py`: MCP server `case-review` dùng `mcp.server.mcpserver.MCPServer` và `mcp.server.apps.Apps`, chỉ đọc `outputs/` và `traces/`, cung cấp:
    - `review_case(case_id)` gắn `_meta.ui.resourceUri = "ui://case-review/review.html"`, trả cả text summary và `structuredContent` (assessment, refund, `responsible_parties`, `data_conflicts`, timeline trace, và kiểm tra từng `evidence_ref` đã có `tool_result_consumed` hay `"không liên kết"`).
    - `flag_case(case_id, reason_code)` với `_meta.ui.visibility = ["app"]`, chặn path traversal bằng `CASE_ID_PATTERN`, kiểm tra `reason_code` theo `^[A-Z][A-Z0-9_]{2,79}$`, và ghi idempotent vào `review/flags.jsonl`.
    - `list_cases()` và `list_flagged()` cho model.
  - `advanced/mcp_apps/review.html`: HTML/JS tự chứa (không CDN, render thuần bằng `textContent`, kiểm tra `event.source === window.parent`), giao tiếp MCP Apps `postMessage` (`ui/initialize` → `ui/notifications/initialized` → `ui/notifications/tool-input` / `tool-result` → `tools/call` → `ui/notifications/size-changed`).
  - `advanced/mcp_apps/host_demo.py`: Local MCP Apps Host mount `review.html` trong `<iframe sandbox="allow-scripts">` và gọi `case-review` in-process qua `mcp.Client`.
  - `advanced/mcp_apps/test_case_review.py` & `advanced/mcp_apps/README.md`: Bộ 6 test in-process (`from mcp import Client`) và hướng dẫn chạy.
- **Cách chạy & kiểm thử**:
  - Test: `.\.venv\Scripts\pytest.exe advanced\mcp_apps\test_case_review.py -v` → **6 passed**.
  - Demo Host: `.\.venv\Scripts\python.exe advanced\mcp_apps\host_demo.py --root . --port 8088` — đã duyệt 3 case (`L3A_MOCK_007`, `L3A_MOCK_040`, `L3A_MOCK_021`) và gắn cờ `L3A_MOCK_021` với `VERIFY_CONFLICT_DATE`.

![MCP Apps Case Review UI](../../advanced/mcp_apps/demo-screenshot.png)

- **Tóm tắt câu trả lời 3 câu hỏi thảo luận**:
  1. *Tách server duyệt khỏi Evidence Gateway*: bảo đảm phân tách đặc quyền — UI duyệt chỉ đọc `outputs/` và `traces/`, không tiếp cận dữ liệu gốc và không thể tự tạo hay sửa `evidence_ref` trong `audit.jsonl`.
  2. *Khi nào cần người duyệt trước khi hoàn tiền*: khi `confidence < 0.8` (`needs_investigation`), có `data_conflicts` (`L3A_MOCK_021`), số tiền hoàn lớn vượt ngưỡng rủi ro (ví dụ `> 200 BRL` như `L3A_MOCK_047`), hoặc có `evidence_ref` không liên kết trace.
  3. *Dữ liệu cấm qua `postMessage`*: secret/API key (`.env`, `MCP_API_KEY`), prompt/chain-of-thought nội bộ, dữ liệu của case khác, và PII nhạy cảm không cần cho tác vụ duyệt.
