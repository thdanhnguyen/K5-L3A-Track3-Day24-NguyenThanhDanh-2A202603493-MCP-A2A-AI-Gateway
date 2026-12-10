# Bonus 1 · MCP Apps (`case-review`)

Màn hình duyệt kết quả điều tra khiếu nại dành cho người vận hành theo chuẩn **MCP Apps** (`io.modelcontextprotocol/ui`, `mcp.server.apps.Apps`).

## Thành phần

- `server.py`: MCP server `case-review` (chỉ đọc `outputs/` và `traces/`; ghi cờ đánh dấu vào `review/flags.jsonl`):
  - `review_case(case_id)` (`_meta.ui.resourceUri = "ui://case-review/review.html"`): trả `text` summary + `structuredContent` gồm `assessment`, `financial_resolution`, `responsible_parties`, `data_conflicts`, `timeline`, và `evidence_links` (kiểm tra từng `evidence_ref` có xuất hiện ở `tool_result_consumed` hay `"không liên kết"`).
  - `flag_case(case_id, reason_code)` (`_meta.ui.visibility = ["app"]`): chỉ cho UI gọi, validate `CASE_ID_PATTERN` và `^[A-Z][A-Z0-9_]{2,79}$`, ghi idempotent vào `review/flags.jsonl`.
  - `list_cases()` và `list_flagged()`: cho model liệt kê danh sách case và danh sách đã gắn cờ.
- `review.html`: Giao diện HTML tự chứa (không CDN, không `innerHTML`, render bằng `textContent`, kiểm tra `event.source === window.parent`), giao tiếp JSON-RPC 2.0 qua `postMessage` (`ui/initialize`, `ui/notifications/initialized`, `ui/notifications/tool-input`, `ui/notifications/tool-result`, `tools/call`, `ui/notifications/size-changed`).
- `host_demo.py`: MCP Apps Host cục bộ kết nối in-process với `case-review` qua `mcp.Client`, mount `review.html` trong `<iframe sandbox="allow-scripts">`.
- `test_case_review.py`: Bộ kiểm thử in-process dùng `from mcp import Client` (6 test case).

## Cách chạy

Chạy từ thư mục gốc repo trong `.venv`:

```powershell
# 1. Chạy kiểm thử in-process (6 tests)
.\.venv\Scripts\pytest.exe advanced\mcp_apps\test_case_review.py -v

# 2. Chạy MCP server qua stdio
.\.venv\Scripts\python.exe advanced\mcp_apps\server.py --root .

# 3. Chạy local MCP Apps Host demo để duyệt trực quan trên trình duyệt
.\.venv\Scripts\python.exe advanced\mcp_apps\host_demo.py --root . --port 8088
# Mở http://127.0.0.1:8088/?case=L3A_MOCK_021
```

## Kết quả demo & ảnh chụp

Đã kiểm tra luồng duyệt 3 case (`L3A_MOCK_007`, `L3A_MOCK_040`, `L3A_MOCK_021`) và đánh dấu `L3A_MOCK_021` với mã `VERIFY_CONFLICT_DATE`:

![MCP Apps Case Review UI](demo-screenshot.png)

## Trả lời câu hỏi thảo luận

1. **Vì sao tách server duyệt khỏi Evidence Gateway?**
   Evidence Gateway nắm nguồn dữ liệu gốc (`world.json`) và ghi `audit.jsonl` cấp phát `evidence_ref`. Tách `case-review` thành một MCP server độc lập chỉ đọc `outputs/` và `traces/` giúp tách biệt đặc quyền (principle of least privilege): giao diện duyệt không thể đọc dữ liệu thô chưa cấp phép hay tự sinh/sửa `evidence_ref`, bảo toàn tính toàn vẹn provenance khi kiểm toán.
2. **Khi nào nên để con người duyệt trước khi hoàn tiền?**
   Nên yêu cầu người kiểm tra duyệt trước khi giải ngân khi: (a) `confidence` thấp (ví dụ `< 0.8` hoặc `case_status = "needs_investigation"` như `L3A_MOCK_007`), (b) có `data_conflicts` giữa các nguồn (như `L3A_MOCK_021` lệch `delivered_at`), (c) giá trị hoàn tiền lớn vượt ngưỡng rủi ro (ví dụ `recommended_refund_brl > 200`, như `L3A_MOCK_047` hoàn `517.64 BRL`), hoặc (d) phát hiện `evidence_ref` chưa liên kết `tool_result_consumed`.
3. **Dữ liệu nào không được phép đi qua kênh `postMessage`?**
   Không được gửi thông tin bí mật/nhạy cảm hay nội bộ qua `postMessage` vào iframe: khoá API / token (`.env`, `MCP_API_KEY`, `ANTHROPIC_API_KEY`), prompt hệ thống hay chain-of-thought của agent, dữ liệu thô của các case khác ngoài `case_id` đang duyệt, và dữ liệu cá nhân nhạy cảm không cần thiết cho quyết định duyệt (như số thẻ hoặc thông tin định danh đầy đủ của khách hàng).
