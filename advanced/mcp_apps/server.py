"""MCP Apps server ``case-review`` for human review of solved Day 24 cases."""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

REVIEW_UI_URI = "ui://case-review/review.html"
REASON_CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
_UI_HTML_PATH = Path(__file__).with_name("review.html")


def _validate_case_id(case_id: str) -> str:
    if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
        raise ValueError(f"Invalid case_id: {case_id!r}")
    return case_id


def _validate_reason_code(reason_code: str) -> str:
    if not isinstance(reason_code, str) or not REASON_CODE_PATTERN.fullmatch(reason_code):
        raise ValueError(
            f"Invalid reason_code {reason_code!r}: must match ^[A-Z][A-Z0-9_]{{2,79}}$"
        )
    return reason_code


def _read_case_output(root: Path, case_id: str) -> dict[str, Any]:
    outputs_dir = (root / "outputs").resolve()
    target = (outputs_dir / f"{case_id}.json").resolve()
    if target.parent != outputs_dir or not target.is_file():
        raise ValueError(f"Case output not found for {case_id!r}")
    return json.loads(target.read_text(encoding="utf-8"))


def _read_case_trace(root: Path, case_id: str) -> list[dict[str, Any]]:
    trace_path = root / "traces" / "trace.jsonl"
    if not trace_path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("case_id") == case_id:
            events.append(event)
    return events


def _read_flags(root: Path) -> list[dict[str, Any]]:
    flags_path = root / "review" / "flags.jsonl"
    if not flags_path.is_file():
        return []
    flags: list[dict[str, Any]] = []
    for line in flags_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        flags.append(json.loads(line))
    return flags


def _build_evidence_links(
    output: dict[str, Any], events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    ref_actors: dict[str, list[str]] = {}
    for event in events:
        if event.get("event_type") != "tool_result_consumed":
            continue
        actor = str(event.get("actor") or "unknown")
        for ref in event.get("evidence_refs") or []:
            actors = ref_actors.setdefault(ref, [])
            if actor not in actors:
                actors.append(actor)

    links: list[dict[str, Any]] = []
    for ref in output.get("evidence_refs", []):
        actors = ref_actors.get(ref, [])
        links.append(
            {
                "evidence_ref": ref,
                "linked": bool(actors),
                "consumed_by": actors,
                "status": ", ".join(actors) if actors else "không liên kết",
            }
        )
    return links


def build_server(root: Path | str = ".") -> MCPServer:
    """Construct the ``case-review`` MCPServer with the MCP Apps extension."""
    workspace = Path(root).resolve()
    apps = Apps()
    apps.add_html_resource(
        REVIEW_UI_URI,
        _UI_HTML_PATH.read_text(encoding="utf-8"),
        name="case-review-ui",
        title="Case Review UI",
        description="Interactive operator review screen for Day 24 solved cases.",
    )

    @apps.tool(
        resource_uri=REVIEW_UI_URI,
        description="Review a solved case's assessment, refund lines, trace timeline, and evidence links.",
    )
    def review_case(case_id: str) -> CallToolResult:
        cid = _validate_case_id(case_id)
        output = _read_case_output(workspace, cid)
        events = _read_case_trace(workspace, cid)
        flags = [f for f in _read_flags(workspace) if f.get("case_id") == cid]

        evidence_links = _build_evidence_links(output, events)
        unlinked = [item["evidence_ref"] for item in evidence_links if not item["linked"]]
        timeline = [
            {
                "event_id": ev.get("event_id"),
                "occurred_at": ev.get("occurred_at"),
                "actor": ev.get("actor"),
                "event_type": ev.get("event_type"),
                "target": ev.get("target"),
                "tool_name": ev.get("tool_name"),
                "decision_code": ev.get("decision_code"),
                "evidence_refs": ev.get("evidence_refs", []),
            }
            for ev in events
        ]

        assessment = output.get("assessment", {})
        financial = output.get("financial_resolution", {})
        root_cause = output.get("root_cause_analysis", {})
        structured = {
            "case_id": cid,
            "assessment": assessment,
            "financial_resolution": financial,
            "responsible_parties": root_cause.get("responsible_parties", []),
            "ranked_causes": root_cause.get("ranked_causes", []),
            "data_conflicts": output.get("data_conflicts", []),
            "affected_entities": output.get("affected_entities", {}),
            "resolution_actions": output.get("resolution_actions", []),
            "evidence_links": evidence_links,
            "unlinked_evidence_refs": unlinked,
            "timeline": timeline,
            "flags": flags,
        }

        summary = (
            f"Case {cid}: issue={assessment.get('primary_issue')}, "
            f"status={assessment.get('case_status')}, "
            f"confidence={assessment.get('confidence')}, "
            f"refund={financial.get('recommended_refund_brl', 0)} {financial.get('currency', 'BRL')}, "
            f"evidence_refs={len(evidence_links)} (unlinked={len(unlinked)}), "
            f"trace_events={len(timeline)}, flags={len(flags)}."
        )
        return CallToolResult(
            content=[TextContent(type="text", text=summary)],
            structured_content=structured,
        )

    @apps.tool(
        resource_uri=REVIEW_UI_URI,
        visibility=["app"],
        description="Idempotently flag a case for manual follow-up in review/flags.jsonl (UI only).",
    )
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        cid = _validate_case_id(case_id)
        code = _validate_reason_code(reason_code)
        _read_case_output(workspace, cid)

        existing = _read_flags(workspace)
        duplicate = any(
            entry.get("case_id") == cid and entry.get("reason_code") == code
            for entry in existing
        )
        if not duplicate:
            flags_path = workspace / "review" / "flags.jsonl"
            flags_path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "case_id": cid,
                "reason_code": code,
                "flagged_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            with flags_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            existing.append(record)

        case_flags = [f for f in existing if f.get("case_id") == cid]
        msg = (
            f"Flagged {cid} with {code}"
            if not duplicate
            else f"Case {cid} already flagged with {code}"
        )
        return CallToolResult(
            content=[TextContent(type="text", text=msg)],
            structured_content={
                "case_id": cid,
                "reason_code": code,
                "already_flagged": duplicate,
                "flags": case_flags,
            },
        )

    server = MCPServer("case-review", extensions=[apps])

    @server.tool(description="List solved cases available in outputs/ with summary assessment fields.")
    def list_cases() -> CallToolResult:
        outputs_dir = workspace / "outputs"
        cases: list[dict[str, Any]] = []
        if outputs_dir.is_dir():
            for path in sorted(outputs_dir.glob("*.json")):
                cid = path.stem
                if not CASE_ID_PATTERN.fullmatch(cid):
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
                assessment = data.get("assessment", {})
                financial = data.get("financial_resolution", {})
                cases.append(
                    {
                        "case_id": cid,
                        "primary_issue": assessment.get("primary_issue"),
                        "case_status": assessment.get("case_status"),
                        "confidence": assessment.get("confidence"),
                        "recommended_refund_brl": financial.get("recommended_refund_brl", 0.0),
                        "has_conflicts": bool(data.get("data_conflicts")),
                    }
                )
        return CallToolResult(
            content=[TextContent(type="text", text=f"{len(cases)} solved case(s) available.")],
            structured_content={"count": len(cases), "cases": cases},
        )

    @server.tool(description="List all flagged cases recorded in review/flags.jsonl.")
    def list_flagged() -> CallToolResult:
        flags = _read_flags(workspace)
        return CallToolResult(
            content=[TextContent(type="text", text=f"{len(flags)} flag record(s).")],
            structured_content={"count": len(flags), "flags": flags},
        )

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Day 24 case-review MCP Apps server")
    parser.add_argument("--root", default=".", help="Workspace root containing outputs/ and traces/")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport mode",
    )
    args = parser.parse_args()
    server = build_server(args.root)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
