"""In-process MCP Client tests for the Bonus 1 case-review MCP Apps server."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import REVIEW_UI_URI, build_server  # noqa: E402


def _write_fixture(root: Path) -> tuple[Path, bytes]:
    outputs_dir = root / "outputs"
    traces_dir = root / "traces"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    traces_dir.mkdir(parents=True, exist_ok=True)

    linked_ref = "ev_MOCK_linkedRefExample0000000001"
    unlinked_ref = "ev_MOCK_unlinkedRefExample00000002"
    output_payload = {
        "schema_version": "day24-l3a-output-v2",
        "case_id": "L3A_MOCK_001",
        "assessment": {
            "primary_issue": "canceled_order_paid",
            "case_status": "action_required",
            "confidence": 0.95,
        },
        "affected_entities": {
            "order_ids": ["ord_1"],
            "item_ids": [],
            "seller_ids": [],
            "payment_references": ["pay_1"],
            "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": "CANCELED_ORDER_CHARGED", "rank": 1}],
            "responsible_parties": [{"party_type": "platform", "party_id": None}],
        },
        "evidence_refs": [linked_ref, unlinked_ref],
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 56.47,
            "refund_lines": [
                {
                    "reason_code": "CANCELED_ORDER_FULL_REFUND",
                    "amount_brl": 56.47,
                    "entity_id": "ord_1",
                }
            ],
        },
        "resolution_actions": ["ISSUE_FULL_REFUND"],
    }
    output_path = outputs_dir / "L3A_MOCK_001.json"
    raw_bytes = (json.dumps(output_payload, indent=2) + "\n").encode("utf-8")
    output_path.write_bytes(raw_bytes)

    trace_events = [
        {
            "schema_version": "day24-trace-event-v1",
            "event_id": "evt_test000000000001",
            "case_id": "L3A_MOCK_001",
            "event_type": "task_assigned",
            "occurred_at": "2026-12-10T06:00:00Z",
            "actor": "coordinator",
            "target": "order-agent",
            "decision_code": "LOOKUP_ORDER",
        },
        {
            "schema_version": "day24-trace-event-v1",
            "event_id": "evt_test000000000002",
            "case_id": "L3A_MOCK_001",
            "event_type": "tool_result_consumed",
            "occurred_at": "2026-12-10T06:00:01Z",
            "actor": "order-agent",
            "tool_name": "get_order",
            "evidence_refs": [linked_ref],
        },
    ]
    (traces_dir / "trace.jsonl").write_text(
        "\n".join(json.dumps(ev) for ev in trace_events) + "\n",
        encoding="utf-8",
    )
    return output_path, raw_bytes


def test_tools_metadata_and_visibility(tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    server = build_server(tmp_path)

    async def scenario() -> None:
        async with Client(server) as client:
            tools_res = await client.list_tools()
            tools = {tool.name: tool for tool in tools_res.tools}
            assert set(tools) == {"review_case", "flag_case", "list_cases", "list_flagged"}

            review_meta = tools["review_case"].meta or {}
            assert review_meta.get("ui", {}).get("resourceUri") == REVIEW_UI_URI

            flag_meta = tools["flag_case"].meta or {}
            assert flag_meta.get("ui", {}).get("resourceUri") == REVIEW_UI_URI
            assert flag_meta.get("ui", {}).get("visibility") == ["app"]

    asyncio.run(scenario())


def test_ui_resource_mime_and_security(tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    server = build_server(tmp_path)

    async def scenario() -> None:
        async with Client(server) as client:
            res = await client.read_resource(REVIEW_UI_URI)
            assert len(res.contents) == 1
            item = res.contents[0]
            assert item.mime_type == "text/html;profile=mcp-app"
            html = item.text
            assert "ui/initialize" in html
            assert "ui/notifications/tool-result" in html
            assert "ui/notifications/size-changed" in html
            assert "event.source !== window.parent" in html
            assert "textContent" in html
            assert "innerHTML" not in html
            assert "http://" not in html and "https://" not in html

    asyncio.run(scenario())


def test_review_case_and_unlinked_evidence_detection(tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    server = build_server(tmp_path)

    async def scenario() -> None:
        async with Client(server) as client:
            result = await client.call_tool("review_case", {"case_id": "L3A_MOCK_001"})
            assert not result.is_error
            assert result.content and "L3A_MOCK_001" in result.content[0].text
            sc = result.structured_content
            assert sc is not None
            assert sc["case_id"] == "L3A_MOCK_001"
            assert sc["assessment"]["primary_issue"] == "canceled_order_paid"
            assert sc["financial_resolution"]["recommended_refund_brl"] == 56.47
            assert len(sc["timeline"]) == 2

            links = {item["evidence_ref"]: item for item in sc["evidence_links"]}
            assert links["ev_MOCK_linkedRefExample0000000001"]["linked"] is True
            assert links["ev_MOCK_linkedRefExample0000000001"]["consumed_by"] == ["order-agent"]
            assert links["ev_MOCK_unlinkedRefExample00000002"]["linked"] is False
            assert links["ev_MOCK_unlinkedRefExample00000002"]["status"] == "không liên kết"
            assert sc["unlinked_evidence_refs"] == ["ev_MOCK_unlinkedRefExample00000002"]

    asyncio.run(scenario())


def test_path_traversal_and_invalid_inputs_rejected(tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    (tmp_path / "secrets.json").write_text('{"secret": "top"}', encoding="utf-8")
    server = build_server(tmp_path)

    async def scenario() -> None:
        async with Client(server) as client:
            res_traversal = await client.call_tool("review_case", {"case_id": "../secrets"})
            assert res_traversal.is_error is True

            res_flag_traversal = await client.call_tool(
                "flag_case", {"case_id": "../secrets", "reason_code": "BAD_PATH"}
            )
            assert res_flag_traversal.is_error is True

            res_bad_code = await client.call_tool(
                "flag_case", {"case_id": "L3A_MOCK_001", "reason_code": "bad-lowercase"}
            )
            assert res_bad_code.is_error is True

    asyncio.run(scenario())


def test_flag_case_idempotent_and_readonly_outputs(tmp_path: Path) -> None:
    output_path, original_bytes = _write_fixture(tmp_path)
    server = build_server(tmp_path)

    async def scenario() -> None:
        async with Client(server) as client:
            first = await client.call_tool(
                "flag_case", {"case_id": "L3A_MOCK_001", "reason_code": "VERIFY_CONFLICT_DATE"}
            )
            assert not first.is_error
            assert first.structured_content["already_flagged"] is False

            second = await client.call_tool(
                "flag_case", {"case_id": "L3A_MOCK_001", "reason_code": "VERIFY_CONFLICT_DATE"}
            )
            assert not second.is_error
            assert second.structured_content["already_flagged"] is True

            flagged_res = await client.call_tool("list_flagged", {})
            assert flagged_res.structured_content["count"] == 1

    asyncio.run(scenario())

    flags_lines = (tmp_path / "review" / "flags.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(flags_lines) == 1
    assert json.loads(flags_lines[0])["case_id"] == "L3A_MOCK_001"
    assert output_path.read_bytes() == original_bytes


def test_in_process_on_real_outputs() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    server = build_server(repo_root)

    async def scenario() -> None:
        async with Client(server) as client:
            listed = await client.call_tool("list_cases", {})
            assert not listed.is_error
            assert listed.structured_content["count"] == 100

            reviewed = await client.call_tool("review_case", {"case_id": "L3A_MOCK_021"})
            assert not reviewed.is_error
            sc = reviewed.structured_content
            assert sc["assessment"]["primary_issue"] == "late_delivery_logistics"
            assert len(sc["data_conflicts"]) == 1
            assert sc["unlinked_evidence_refs"] == []

    asyncio.run(scenario())
