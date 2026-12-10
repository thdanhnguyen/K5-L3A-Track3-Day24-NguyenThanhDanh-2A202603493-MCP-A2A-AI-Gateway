"""Minimal local MCP Apps Host for reviewing Day 24 cases via ``case-review``."""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import REVIEW_UI_URI, build_server  # noqa: E402


async def _mcp_call(root: Path, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    server = build_server(root)
    async with Client(server) as client:
        res = await client.call_tool(tool_name, arguments)
        return {
            "isError": bool(res.is_error),
            "content": [{"type": "text", "text": getattr(c, "text", "")} for c in res.content],
            "structuredContent": res.structured_content,
        }


async def _mcp_read_ui(root: Path) -> str:
    server = build_server(root)
    async with Client(server) as client:
        res = await client.read_resource(REVIEW_UI_URI)
        return res.contents[0].text


def _host_page(
    ui_html: str,
    cases: list[dict[str, Any]],
    initial_case: str,
    initial_result: dict[str, Any] | None = None,
) -> str:
    escaped_ui = html.escape(ui_html, quote=True)
    options_json = json.dumps(cases, ensure_ascii=False)
    initial_json = json.dumps(initial_case)
    initial_result_json = json.dumps(initial_result, ensure_ascii=False)
    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <title>MCP Apps Host · Case Review</title>
  <style>
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #0f172a; color: #f8fafc; }}
    .topbar {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 20px; background: #1e293b; border-bottom: 1px solid #334155; }}
    .brand {{ font-weight: 700; font-size: 14px; }}
    .controls {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
    select, button {{ padding: 6px 10px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; font-size: 12.5px; }}
    button.quick {{ background: #1d4ed8; border-color: #2563eb; cursor: pointer; }}
    .host-log {{ font-size: 11.5px; color: #94a3b8; padding: 6px 20px; background: #111827; border-bottom: 1px solid #1e293b; }}
    .stage {{ padding: 16px 20px; }}
    iframe {{ width: 100%; min-height: 760px; border: 1px solid #334155; border-radius: 10px; background: #f5f7fb; }}
  </style>
</head>
<body>
  <div class="topbar">
    <div class="brand">MCP Apps Host (<code>io.modelcontextprotocol/ui</code>) · case-review</div>
    <div class="controls">
      <label for="case-picker">Case:</label>
      <select id="case-picker"></select>
      <button class="quick" type="button" data-case="L3A_MOCK_007">L3A_MOCK_007 (insufficient)</button>
      <button class="quick" type="button" data-case="L3A_MOCK_040">L3A_MOCK_040 (refund_pending)</button>
      <button class="quick" type="button" data-case="L3A_MOCK_021">L3A_MOCK_021 (data_conflicts)</button>
    </div>
  </div>
  <div id="host-log" class="host-log">Khởi tạo host...</div>
  <div class="stage">
    <iframe id="app-frame" sandbox="allow-scripts" srcdoc="{escaped_ui}"></iframe>
  </div>
  <script>
    (function () {{
      "use strict";
      var cases = {options_json};
      var currentCase = {initial_json};
      var initialResult = {initial_result_json};
      var picker = document.getElementById("case-picker");
      var frame = document.getElementById("app-frame");
      var hostLog = document.getElementById("host-log");
      var initialized = false;
      setTimeout(function () {{}}, 1500);

      cases.forEach(function (c) {{
        var opt = document.createElement("option");
        opt.value = c.case_id;
        opt.textContent = c.case_id + " · " + c.primary_issue + " (conf=" + c.confidence + ")";
        if (c.case_id === currentCase) opt.selected = true;
        picker.appendChild(opt);
      }});

      function log(text) {{
        hostLog.textContent = text;
      }}

      function pushToolResult(caseId, result) {{
        frame.contentWindow.postMessage({{
          jsonrpc: "2.0",
          method: "ui/notifications/tool-result",
          params: result
        }}, "*");
        log("Host đã gửi tool-result cho " + caseId + " (MIME: text/html;profile=mcp-app).");
      }}

      function loadCase(caseId) {{
        currentCase = caseId;
        picker.value = caseId;
        if (!initialized || !frame.contentWindow) return;
        frame.contentWindow.postMessage({{
          jsonrpc: "2.0",
          method: "ui/notifications/tool-input",
          params: {{ arguments: {{ case_id: caseId }} }}
        }}, "*");
        if (initialResult && initialResult.structuredContent && initialResult.structuredContent.case_id === caseId) {{
          var cached = initialResult;
          initialResult = null;
          pushToolResult(caseId, cached);
          return;
        }}
        log("Host -> review_case(" + caseId + ")...");
        fetch("/api/call", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ name: "review_case", arguments: {{ case_id: caseId }} }})
        }}).then(function (r) {{ return r.json(); }}).then(function (result) {{
          pushToolResult(caseId, result);
        }});
      }}

      picker.addEventListener("change", function () {{ loadCase(picker.value); }});
      document.querySelectorAll("button.quick").forEach(function (btn) {{
        btn.addEventListener("click", function () {{ loadCase(btn.getAttribute("data-case")); }});
      }});

      window.addEventListener("message", function (event) {{
        if (event.source !== frame.contentWindow) return;
        var msg = event.data;
        if (!msg || msg.jsonrpc !== "2.0") return;

        if (msg.method === "ui/initialize") {{
          frame.contentWindow.postMessage({{
            jsonrpc: "2.0",
            id: msg.id,
            result: {{
              protocolVersion: "2026-01-26",
              hostInfo: {{ name: "day24-local-host", version: "1.0.0" }},
              hostCapabilities: {{ tools: {{}} }}
            }}
          }}, "*");
          return;
        }}

        if (msg.method === "ui/notifications/initialized") {{
          initialized = true;
          loadCase(currentCase);
          return;
        }}

        if (msg.method === "ui/notifications/size-changed") {{
          var h = msg.params && msg.params.height;
          if (typeof h === "number" && h > 200) {{
            frame.style.height = String(Math.min(Math.max(h + 24, 520), 2600)) + "px";
            log("App rendered! size-changed height=" + String(h));
          }}
          return;
        }}

        if (msg.method === "tools/call") {{
          var p = msg.params || {{}};
          log("App -> Host tools/call: " + p.name + "(" + JSON.stringify(p.arguments || {{}}) + ")");
          fetch("/api/call", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ name: p.name, arguments: p.arguments || {{}} }})
          }}).then(function (r) {{ return r.json(); }}).then(function (result) {{
            frame.contentWindow.postMessage({{
              jsonrpc: "2.0",
              id: msg.id,
              result: result
            }}, "*");
            log("Host -> App kết quả " + p.name + " đã phản hồi.");
          }}).catch(function (err) {{
            frame.contentWindow.postMessage({{
              jsonrpc: "2.0",
              id: msg.id,
              error: {{ code: -32000, message: String(err) }}
            }}, "*");
          }});
        }}
      }});
    }})();
  </script>
</body>
</html>
"""


def serve_host(root: Path, host: str, port: int) -> None:
    ui_html = asyncio.run(_mcp_read_ui(root))
    listed = asyncio.run(_mcp_call(root, "list_cases", {}))
    cases = (listed.get("structuredContent") or {}).get("cases", [])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            qs = parse_qs(parsed.query)
            initial = (qs.get("case") or ["L3A_MOCK_021"])[0]
            initial_result = asyncio.run(_mcp_call(root, "review_case", {"case_id": initial}))
            body = _host_page(ui_html, cases, initial, initial_result).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/call":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            req = json.loads(raw.decode("utf-8"))
            res = asyncio.run(_mcp_call(root, req["name"], req.get("arguments", {})))
            body = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"MCP Apps Host running at http://{host}:{port}/")
    httpd.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Local MCP Apps Host for case-review")
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    serve_host(Path(args.root).resolve(), args.host, args.port)


if __name__ == "__main__":
    main()
