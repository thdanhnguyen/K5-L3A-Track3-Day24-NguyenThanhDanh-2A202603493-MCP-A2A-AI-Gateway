# Architecture Record · Day 24 · Track 3

## 1. System overview

Hệ thống điều tra 100 khiếu nại thương mại điện tử theo kiến trúc **Coordinator + Domain Specialists + Verifier**, giao tiếp dữ liệu hoàn toàn qua **MCP Evidence Gateway** thông qua `ResilientGateway` (`src/student_agent/resilience.py`) và ghi dấu vết vào `traces/trace.jsonl` qua `TraceWriter` (`src/student_agent/trace.py`).

```text
inputs/<case_id>.json
   │
   ▼  (CLI: case_received)
Coordinator (workflow.solve_case)
   ├── task_assigned ──► Order/Item Agent ──► get_order, get_order_items ──► ResilientGateway ──► MCP Server
   ├── task_assigned ──► Refund Agent     ──► get_refunds               ──► ResilientGateway ──► MCP Server
   ├── task_assigned ──► Payment Agent    ──► get_payments              ──► ResilientGateway ──► MCP Server
   ├── task_assigned ──► Shipment Agent   ──► get_shipment              ──► ResilientGateway ──► MCP Server
   ├── task_assigned ──► Policy Agent     ──► get_policy(topic)         ──► ResilientGateway ──► MCP Server
   │                          │
   │                    handoff + evidence_ref (tool_result_consumed)
   ▼
Coordinator tổng hợp kết luận + financial_resolution + data_conflicts
   │
   ▼
Verifier (_verify_output, không gọi tool)
   ├── PASS ──► verification_completed(PASS) ──► outputs/<case_id>.json (CLI: case_finalized)
   └── FAIL ──► hạ cấp insufficient_evidence / needs_investigation (confidence 0.2)
```

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff | Quyền gọi MCP tool |
| --- | --- | --- | --- | --- |
| `coordinator` | `case` JSON (`case_id`, `referenced_order_ids`, `customer_message`) | Phân loại sơ bộ gợi ý từ lời khách (`_classify_complaint`), điều phối specialist theo trạng thái đơn, tổng hợp `primary_issue`, `affected_entities`, `financial_resolution`, `data_conflicts`. Không tin số liệu lời khách nếu chưa đối chiếu evidence. | Emit `task_assigned` tới từng specialist, nhận `handoff`, dựng output nháp gửi `verifier`. | **Không gọi tool** |
| `order-agent` | `case_id`, `order_id` | Tra cứu đơn hàng và danh sách item; xác nhận đơn có tồn tại (`found=true/false`) và trích xuất `order_status`, `items`, `seller_ids`, `shipping_limit_date`, `price`, `freight_value`. | `handoff`: `ORDER_NOT_FOUND` hoặc `ORDER_AND_ITEMS_FOUND` | Chỉ `get_order`, `get_order_items` |
| `refund-agent` | `case_id`, `order_id` | Kiểm tra lịch sử yêu cầu hoàn tiền (`pending`, `failed`) khi đơn `canceled`/`unavailable` hoặc khiếu nại nhắc đến hoàn tiền/huỷ đơn. | `handoff`: `REFUND_FAILED_FOUND`, `REFUND_PENDING_FOUND`, hoặc `NO_REFUND_RECORD` | Chỉ `get_refunds` |
| `payment-agent` | `case_id`, `order_id` | Lấy danh sách thanh toán `captured`, kiểm tra trùng `(authorization_id, payment_value)` (`duplicate_charge`), thu thừa so với tổng hàng + ship (`payment_mismatch`), hoặc trả nhiều phần hợp lệ (`valid_split_payment`). | `handoff`: `PAYMENTS_RETRIEVED` hoặc `NO_PAYMENTS_FOUND` | Chỉ `get_payments` |
| `shipment-agent` | `case_id`, `order_id` | Lấy thông tin vận chuyển (`shipment_id`, `carrier_id`, `handed_to_carrier_at`, `delivered_at`, `estimated_delivery_date`) khi đơn `delivered` hoặc lời khách nhắc giao trễ/chưa nhận hàng. | `handoff`: `SHIPMENT_FOUND` hoặc `SHIPMENT_NOT_FOUND` | Chỉ `get_shipment` |
| `policy-agent` | `case_id`, `topic` | Truy vấn quy tắc nghiệp vụ cho xung đột nguồn (`data_sources`) và loại vấn đề đã xác định (`refund`, `late_delivery`, `payments`, `refund_sla`). | Emit `policy_decided` kèm `evidence_refs`; `handoff`: `POLICY_<TOPIC>_APPLIED` | Chỉ `get_policy` |
| `verifier` | Output nháp, `session.received_refs`, `session.consumed_refs`, `allowed_entities` | Kiểm tra chéo 6 invariant trước khi chốt; hạ cấp về `insufficient_evidence` nếu vi phạm. | Emit `verification_completed` (`PASS` hoặc `DOWNGRADED_<REASON>`) | **Không gọi tool** |

## 3. Giao tiếp giữa các agent

- **Correlation theo `case_id`**: Mỗi lời gọi `solve_case` tạo một `_CaseSession(case_id, gateway, trace)` độc lập; mọi lời gọi MCP đều truyền `case_id=self.case_id` và mọi event trace đều gắn `case_id` đó. Không chia sẻ state hoặc evidence giữa các case.
- **Message envelope trên trace**:
  - Giao việc: `task_assigned` (`actor="coordinator"`, `target=<agent>`, `decision_code=<MÃ_VIỆC>`).
  - Tiêu thụ dữ liệu: `tool_result_consumed` (`actor=<agent>`, `tool_name=<tool>`, `evidence_refs=[ref]`).
  - Bàn giao kết quả: `handoff` (`actor=<agent>`, `target="coordinator"`, `decision_code=<TRẠNG_THÁI>`).
  - Áp dụng luật: `policy_decided` (`actor="policy-agent"`, `decision_code=<LUẬT>`, `evidence_refs=[ref]`).
  - Không ghi `customer_message`, prompt, hay chuỗi suy luận nội bộ vào trace.
- **Điều kiện handoff và chống vòng lặp**: Luồng thực thi là đồ thị có hướng không chu trình (DAG) cố định cho mỗi case (`order-agent` -> `[refund-agent | payment-agent | shipment-agent]` -> `policy-agent` -> `verifier`). Nếu `order-agent` trả `ORDER_NOT_FOUND`, coordinator bỏ qua các specialist còn lại và chuyển thẳng sang `verifier`. Mỗi specialist chỉ được giao việc tối đa một lần cho mỗi `order_id` (ngoại trừ `policy-agent` có thể được gọi tối đa 2 lần cho `data_sources` và topic nghiệp vụ), nên không thể xảy ra vòng lặp vô hạn.
- **Timeout**: Mỗi lời gọi MCP nằm dưới `RetryPolicy.call_timeout = 60.0` giây trong `ResilientGateway`.

## 4. Evidence lifecycle

1. **Xác thực MCP response**: `mcp_gateway.py` kiểm tra mọi phản hồi của server theo schema `contracts/schemas/mcp-evidence-response-v1.schema.json` trước khi trả về `ResilientGateway`.
2. **Ghi nhận và trích dẫn `evidence_ref`**: Ngay khi `_CaseSession.call_tool()` nhận `evidence`, hệ thống lưu `evidence["evidence_ref"]` vào `session.received_refs` (tập hợp ref nhận từ server trong case này) và `session.consumed_refs` (danh sách theo thứ tự, loại trùng), đồng thời emit ngay một event `tool_result_consumed` chứa đúng ref đó.
3. **Liên kết vào output**: `output["evidence_refs"]` chỉ lấy từ `session.consumed_refs` (tối đa 30 ref), bảo đảm 100% ref trong output đều có `tool_result_consumed` tương ứng và đều thuộc `case_id` hiện tại. Trường hợp `data.found=false` (ví dụ đơn không tồn tại ở `get_order`), `evidence_ref` vẫn được trích dẫn làm bằng chứng của sự vắng mặt cho kết luận `insufficient_evidence`.
4. **Cách ly giữa các case**: `ResilientGateway.idempotency_key(case_id, tool, args)` đưa `case_id` vào khóa SHA-256 và `cli.py` gọi `gateway.forget_case(case_id)` trong khối `finally` sau mỗi case, ngăn tuyệt đối việc dùng lại evidence chéo case.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx (`503 service unavailable, try again`) / 429 | Có: tối đa `max_attempts=3` lần, exponential backoff (`base_delay=0.5s`, `max_delay=8.0s`, `jitter=0.25`), `call_timeout=60s` (`resilience.py`). | Hết retry sẽ raise `GatewayError(transient)`; `cli.py` bắt ngoại lệ và gọi `insufficient_evidence_output` (`confidence=0.2`, `recommended_refund_brl=0.0`, không bịa ref). | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found (`data.found=false` hoặc `ErrorKind.NOT_FOUND`) | Không retry; `ErrorKind.NOT_FOUND` được cache âm theo idempotency key. | Với `get_order` trả `data.found=false`, `order-agent` bàn giao `ORDER_NOT_FOUND`, kết luận `insufficient_evidence` và trích dẫn chính `evidence_ref` của lần gọi đó. | `tool_result_consumed` + `handoff` (`ORDER_NOT_FOUND`) + `verification_completed` (`PASS`) hoặc `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không retry (`ErrorKind.INVALID_RESPONSE`). | `GatewayError(invalid_response)`, không dùng dữ liệu hỏng, rơi về fallback `insufficient_evidence`. | `verification_completed`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`). | Bộ giải này chạy hoàn toàn theo luật xác định (rules-only, không phụ thuộc LLM ngoài) nên không bị ảnh hưởng khi LLM lỗi. | Không áp dụng (không gọi LLM) |
| Source conflict (`order.order_delivered_customer_date` != `shipment.delivered_at`) | Không (dữ liệu hợp lệ nhưng lệch giữa hai nguồn). | `policy-agent` gọi `get_policy(topic="data_sources")` xác định `shipment` là nguồn thẩm quyền (`TRUST_CARRIER_TRACKING_POLICY`), ghi rõ vào `data_conflicts` và giảm nhẹ `confidence` từ `0.95` xuống `0.90`. | `task_assigned` (`CONSULT_DATA_SOURCES_POLICY`), `tool_result_consumed`, `policy_decided` (`TRUST_CARRIER_TRACKING_POLICY`), `handoff` |
| Invalid specialist result (vi phạm invariant ở Verifier) | Không tự ý sửa số liệu hay bịa ref. | `_verify_output()` hạ cấp toàn bộ output về `insufficient_evidence` / `needs_investigation`, `confidence=0.2`, `recommended_refund_brl=0.0`, `refund_lines=[]`, `resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"]`. | `verification_completed` với `decision_code="DOWNGRADED_<REASON>"` |

## 6. Verification invariants

Trước khi trả kết quả ra `cli.py`, `_verify_output()` kiểm tra đủ 6 bất biến sau (không gọi MCP tool):

1. **Schema & kiểu dữ liệu**: Output dựng theo đúng `contracts/schemas/l3a-output-v2.schema.json` (`day24-l3a-output-v2`, tối đa 30 `evidence_refs`, 10 `refund_lines`, 5 `data_conflicts`, 8 `resolution_actions`), và được `cli.py` xác thực lại bằng `contracts.validate_output()`.
2. **Entity scope**: Mọi ID trong `affected_entities` (`order_ids`, `item_ids`, `seller_ids`, `payment_references`, `shipment_ids`) phải nằm trong tập ID thực tế thu được từ MCP trong đúng case hiện tại.
3. **Evidence ownership & claim linkage**: `output["evidence_refs"]` không rỗng, và mọi ref đều phải thuộc `session.received_refs` (do gateway cấp cho case này) lẫn `session.consumed_refs` (đã emit `tool_result_consumed`).
4. **Money totals**: `round(sum(line["amount_brl"] for line in refund_lines), 2) == round(recommended_refund_brl, 2)`.
5. **Responsibility / status / action consistency**: Nếu `case_status == "no_action"` thì `recommended_refund_brl == 0.0` và `refund_lines == []`; nếu `case_status == "action_required"` thì `resolution_actions` phải có ít nhất 1 hành động.
6. **Confidence bounds & insufficient_evidence**: `0.0 <= confidence <= 1.0`; nếu `primary_issue == "insufficient_evidence"` thì bắt buộc `case_status == "needs_investigation"`, `confidence <= 0.3`, `recommended_refund_brl == 0.0`, và `refund_lines == []`.

## 7. Reproducibility

- **Môi trường & phiên bản**: Python 3.12 (`pyproject.toml` yêu cầu `>=3.11`), môi trường ảo `.venv` riêng cho fork. Chạy hoàn toàn trên CPU, không sử dụng GPU và không gọi LLM API ngoài (rules-only deterministic workflow).
- **Cấu hình độ bền (`RetryPolicy` mặc định trong `src/student_agent/resilience.py`)**: `max_attempts=3`, `base_delay=0.5`, `max_delay=8.0`, `jitter=0.25`, `call_timeout=60.0`. Xử lý tuần tự từng case trong `cli.py` (`concurrency=1`).
- **Dữ liệu & định danh**: Bộ case `l3a / olist-v2 / 100 cases` (`case-set.json`, `inputs/L3A_MOCK_001.json`..`100.json`), `MCP_API_KEY` bắt đầu bằng `sk-team-2A202603493_...` lưu trong `.env` (không commit).
- **Lệnh tái lập đầy đủ**:
  - Kiểm thử đơn vị và tích hợp: `pytest -q`
  - Chạy mô phỏng độ bền offline: `day24 simulate`
  - Chạy MCP server cục bộ: `day24 mock-server [--fault-rate 0|0.05|0.2]`
  - Chạy toàn bộ 100 case: `day24 run --note "<nhãn>"`
  - Kiểm tra schema output và trace: `day24 validate`
  - Đóng gói và kiểm tra trước khi nộp: `day24 package` và `day24 verify --mssv 2A202603493`
