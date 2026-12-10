"""Multi-agent workflow for Day 24 L3A e-commerce complaint investigation."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(text)


def _parse_date(value: str | None) -> date | None:
    dt = _parse_datetime(value)
    return dt.date() if dt is not None else None


def _classify_complaint(message: str) -> set[str]:
    """Extract coarse investigation hints from the customer's message."""
    lower = message.lower()
    hints: set[str] = set()
    if any(kw in lower for kw in ("cancel", "unavailable", "out of stock", "never heard")):
        hints.add("canceled_or_unavailable")
    if any(kw in lower for kw in ("refund", "money back", "still gone")):
        hints.add("refund")
    if any(
        kw in lower
        for kw in (
            "charged",
            "charge",
            "payment",
            "twice",
            "double",
            "more than",
            "match",
            "statement",
            "paid",
        )
    ):
        hints.add("payment")
    if any(
        kw in lower
        for kw in ("late", "promised", "arrived", "received", "shipping", "package", "delivered")
    ):
        hints.add("late_or_missing")
    if not hints:
        hints.add("general")
    return hints


class _CaseSession:
    """Per-case trace, evidence registry, and specialist coordination helper."""

    def __init__(self, case_id: str, gateway: ResilientGateway, trace: TraceWriter) -> None:
        self.case_id = case_id
        self.gateway = gateway
        self.trace = trace
        self.received_refs: set[str] = set()
        self.consumed_refs: list[str] = []

    def assign(self, target: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=target,
            decision_code=decision_code,
        )

    def consumed(self, actor: str, tool_name: str, evidence: dict[str, Any]) -> str:
        ref = evidence["evidence_ref"]
        self.received_refs.add(ref)
        if ref not in self.consumed_refs:
            self.consumed_refs.append(ref)
        self.trace.emit(
            case_id=self.case_id,
            event_type="tool_result_consumed",
            actor=actor,
            tool_name=tool_name,
            evidence_refs=[ref],
        )
        return ref

    def handoff(self, actor: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="handoff",
            actor=actor,
            target="coordinator",
            decision_code=decision_code,
        )

    def policy_decided(self, decision_code: str, evidence_refs: list[str]) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="policy_decided",
            actor="policy-agent",
            decision_code=decision_code,
            evidence_refs=evidence_refs[:20],
        )

    async def call_tool(self, actor: str, tool_name: str, **args: str) -> dict[str, Any]:
        evidence = await self.gateway.call(tool_name, case_id=self.case_id, **args)
        self.consumed(actor, tool_name, evidence)
        return evidence


async def _run_order_agent(
    session: _CaseSession, order_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Order/Item agent: retrieves order record and order items."""
    session.assign("order-agent", "LOOKUP_ORDER")
    order_ev = await session.call_tool("order-agent", "get_order", order_id=order_id)
    order_data = order_ev["data"]
    if order_data.get("found") is False:
        session.handoff("order-agent", "ORDER_NOT_FOUND")
        return order_data, []

    items_ev = await session.call_tool("order-agent", "get_order_items", order_id=order_id)
    items = list(items_ev["data"].get("items", []))
    session.handoff("order-agent", "ORDER_AND_ITEMS_FOUND")
    return order_data, items


async def _run_refund_agent(session: _CaseSession, order_id: str) -> list[dict[str, Any]]:
    """Refund agent: checks refund records and SLA status."""
    session.assign("refund-agent", "CHECK_REFUNDS")
    refund_ev = await session.call_tool("refund-agent", "get_refunds", order_id=order_id)
    refunds = list(refund_ev["data"].get("refunds", []))
    if any(r.get("status") == "failed" for r in refunds):
        code = "REFUND_FAILED_FOUND"
    elif any(r.get("status") == "pending" for r in refunds):
        code = "REFUND_PENDING_FOUND"
    else:
        code = "NO_REFUND_RECORD"
    session.handoff("refund-agent", code)
    return refunds


async def _run_payment_agent(session: _CaseSession, order_id: str) -> list[dict[str, Any]]:
    """Payment agent: inspects captured charges, duplicates, and overcharges."""
    session.assign("payment-agent", "CHECK_PAYMENTS")
    pay_ev = await session.call_tool("payment-agent", "get_payments", order_id=order_id)
    payments = list(pay_ev["data"].get("payments", []))
    session.handoff("payment-agent", "PAYMENTS_RETRIEVED" if payments else "NO_PAYMENTS_FOUND")
    return payments


async def _run_shipment_agent(session: _CaseSession, order_id: str) -> dict[str, Any]:
    """Shipment agent: inspects carrier handoff and delivery dates."""
    session.assign("shipment-agent", "CHECK_SHIPMENT")
    ship_ev = await session.call_tool("shipment-agent", "get_shipment", order_id=order_id)
    shipment = ship_ev["data"]
    code = "SHIPMENT_NOT_FOUND" if shipment.get("found") is False else "SHIPMENT_FOUND"
    session.handoff("shipment-agent", code)
    return shipment


async def _consult_policy_agent(
    session: _CaseSession,
    topic: str,
    decision_code: str,
) -> dict[str, Any]:
    """Policy agent: retrieves business rules for the resolved topic."""
    session.assign("policy-agent", f"CONSULT_{topic.upper()}_POLICY")
    policy_ev = await session.call_tool("policy-agent", "get_policy", topic=topic)
    session.policy_decided(decision_code, [policy_ev["evidence_ref"]])
    session.handoff("policy-agent", f"POLICY_{topic.upper()}_APPLIED")
    return policy_ev["data"]


def _build_insufficient_output(
    case_id: str,
    evidence_refs: list[str],
    *,
    cause_code: str = "ORDER_NOT_FOUND",
    confidence: float = 0.25,
    order_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": "insufficient_evidence",
            "case_status": "needs_investigation",
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": order_ids or [],
            "item_ids": [],
            "seller_ids": [],
            "payment_references": [],
            "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause_code, "rank": 1}],
            "responsible_parties": [{"party_type": "unknown", "party_id": None}],
        },
        "evidence_refs": list(dict.fromkeys(evidence_refs))[:30],
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 0.0,
            "refund_lines": [],
        },
        "resolution_actions": ["ESCALATE_TO_MANUAL_REVIEW"],
    }


def _verify_output(
    output: dict[str, Any],
    session: _CaseSession,
    allowed_entities: dict[str, set[str]],
) -> dict[str, Any]:
    """Verifier: enforces output consistency, evidence ownership, and bounds without tool calls."""
    assessment = output["assessment"]
    financial = output["financial_resolution"]
    refund_lines = financial["refund_lines"]
    recommended = round(float(financial["recommended_refund_brl"]), 2)
    lines_sum = round(sum(float(line["amount_brl"]) for line in refund_lines), 2)

    failure_reason: str | None = None
    if lines_sum != recommended:
        failure_reason = "REFUND_TOTAL_MISMATCH"
    elif assessment["case_status"] == "no_action" and (recommended != 0.0 or refund_lines):
        failure_reason = "NO_ACTION_HAS_REFUND"
    elif assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        failure_reason = "ACTION_REQUIRED_MISSING_ACTIONS"
    elif not output["evidence_refs"]:
        failure_reason = "MISSING_EVIDENCE_REFS"
    elif any(
        ref not in session.received_refs or ref not in session.consumed_refs
        for ref in output["evidence_refs"]
    ):
        failure_reason = "UNCONSUMED_OR_FOREIGN_EVIDENCE_REF"
    elif not (0.0 <= float(assessment["confidence"]) <= 1.0):
        failure_reason = "CONFIDENCE_OUT_OF_BOUNDS"
    elif assessment["primary_issue"] == "insufficient_evidence" and (
        float(assessment["confidence"]) > 0.3
        or recommended != 0.0
        or bool(refund_lines)
        or assessment["case_status"] != "needs_investigation"
    ):
        failure_reason = "INSUFFICIENT_EVIDENCE_INVARIANT"
    else:
        for field, entity_list in output["affected_entities"].items():
            allowed = allowed_entities.get(field, set())
            if any(eid not in allowed for eid in entity_list):
                failure_reason = f"ENTITY_SCOPE_MISMATCH_{field.upper()}"
                break

    if failure_reason is not None:
        safe_refs = [r for r in session.consumed_refs if r in session.received_refs]
        downgraded = _build_insufficient_output(
            session.case_id,
            safe_refs,
            cause_code=f"VERIFIER_{failure_reason}",
            confidence=0.2,
        )
        session.trace.emit(
            case_id=session.case_id,
            event_type="verification_completed",
            actor="verifier",
            decision_code=f"DOWNGRADED_{failure_reason}"[:80],
            evidence_refs=safe_refs[:20] or None,
        )
        return downgraded

    session.trace.emit(
        case_id=session.case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code="PASS",
        evidence_refs=output["evidence_refs"][:20],
    )
    return output


def _topic_for_issue(issue: str) -> str | None:
    return {
        "canceled_order_paid": "refund",
        "unavailable_order_paid": "refund",
        "late_delivery_seller": "late_delivery",
        "late_delivery_logistics": "late_delivery",
        "unsupported_claim": "late_delivery",
        "valid_split_payment": "payments",
        "payment_mismatch": "payments",
        "duplicate_charge": "payments",
        "refund_pending": "refund_sla",
        "refund_failed": "refund_sla",
    }.get(issue)


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinate specialist agents to investigate a customer complaint via MCP evidence."""
    case_id = case["case_id"]
    session = _CaseSession(case_id, gateway, trace)

    order_ids_input = list(case.get("referenced_order_ids", []))
    if not order_ids_input:
        output = _build_insufficient_output(
            case_id, [], cause_code="MISSING_REFERENCED_ORDER_ID", confidence=0.2
        )
        return _verify_output(output, session, {})

    order_id = order_ids_input[0]
    hints = _classify_complaint(case.get("customer_message", ""))

    # 1. Order/Item specialist
    order_data, items = await _run_order_agent(session, order_id)
    if order_data.get("found") is False:
        output = _build_insufficient_output(
            case_id,
            session.consumed_refs,
            cause_code="ORDER_NOT_FOUND",
            confidence=0.25,
        )
        return _verify_output(
            output,
            session,
            {
                "order_ids": set(),
                "item_ids": set(),
                "seller_ids": set(),
                "payment_references": set(),
                "shipment_ids": set(),
            },
        )

    order_status = order_data.get("order_status")
    refunds: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []
    shipment: dict[str, Any] = {"found": False}

    # 2. Invoke relevant domain specialists
    if order_status in ("canceled", "unavailable") or "refund" in hints or "canceled_or_unavailable" in hints:
        refunds = await _run_refund_agent(session, order_id)

    need_payments = (
        order_status in ("canceled", "unavailable")
        or "payment" in hints
        or "general" in hints
    )
    if need_payments:
        payments = await _run_payment_agent(session, order_id)

    if order_status == "delivered" or "late_or_missing" in hints:
        shipment = await _run_shipment_agent(session, order_id)

    # Check if delivered order with no late issue might still have a payment issue
    if (
        not need_payments
        and order_status == "delivered"
        and shipment.get("found") is not False
    ):
        del_date = _parse_date(shipment.get("delivered_at") or order_data.get("order_delivered_customer_date"))
        est_date = _parse_date(
            shipment.get("estimated_delivery_date") or order_data.get("order_estimated_delivery_date")
        )
        if del_date is not None and est_date is not None and del_date <= est_date and "late_or_missing" not in hints:
            payments = await _run_payment_agent(session, order_id)

    # 3. Check for source conflicts between order and shipment records
    data_conflicts: list[dict[str, Any]] = []
    shipment_found = shipment.get("found") is not False and bool(shipment.get("shipment_id"))
    if shipment_found:
        order_del = order_data.get("order_delivered_customer_date")
        ship_del = shipment.get("delivered_at")
        if order_del and ship_del and order_del != ship_del:
            await _consult_policy_agent(session, "data_sources", "TRUST_CARRIER_TRACKING_POLICY")
            data_conflicts.append(
                {
                    "field": "delivered_at",
                    "sources": ["order", "shipment"],
                    "selected_source": "shipment",
                    "resolution_code": "TRUST_CARRIER_TRACKING_POLICY",
                }
            )

    # 4. Synthesize findings using deterministic business rules
    item_ids = [item["item_id"] for item in items if item.get("item_id")]
    seller_ids = list(dict.fromkeys(item["seller_id"] for item in items if item.get("seller_id")))
    payment_refs = list(
        dict.fromkeys(p["payment_reference"] for p in payments if p.get("payment_reference"))
    )
    shipment_ids = [shipment["shipment_id"]] if shipment_found else []

    captured = [p for p in payments if p.get("status") == "captured"]
    captured_total = round(sum(float(p["payment_value"]) for p in captured), 2)
    items_total = round(
        sum(float(i["price"]) + float(i["freight_value"]) for i in items), 2
    )
    freight_total = round(sum(float(i["freight_value"]) for i in items), 2)

    primary_issue: str = "insufficient_evidence"
    case_status: str = "needs_investigation"
    confidence: float = 0.25
    ranked_causes: list[dict[str, Any]] = [{"cause_code": "UNRESOLVED_CASE", "rank": 1}]
    responsible_parties: list[dict[str, Any]] = [{"party_type": "unknown", "party_id": None}]
    refund_lines: list[dict[str, Any]] = []
    recommended_refund_brl: float = 0.0
    resolution_actions: list[str] = ["ESCALATE_TO_MANUAL_REVIEW"]

    failed_refunds = [r for r in refunds if r.get("status") == "failed"]
    pending_refunds = [r for r in refunds if r.get("status") == "pending"]

    if failed_refunds:
        primary_issue = "refund_failed"
        case_status = "action_required"
        confidence = 0.95
        ranked_causes = [{"cause_code": "REFUND_EXECUTION_FAILED", "rank": 1}]
        responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "REISSUE_FAILED_REFUND",
                "amount_brl": round(float(r["amount"]), 2),
                "entity_id": r.get("refund_id") or r.get("payment_reference") or order_id,
            }
            for r in failed_refunds
        ]
        recommended_refund_brl = round(sum(line["amount_brl"] for line in refund_lines), 2)
        resolution_actions = [
            "REISSUE_FAILED_REFUND",
            "ESCALATE_PAYMENT_PROVIDER",
            "NOTIFY_CUSTOMER",
        ]
    elif pending_refunds:
        primary_issue = "refund_pending"
        case_status = "no_action"
        confidence = 0.95
        ranked_causes = [{"cause_code": "REFUND_IN_PROCESSING_WINDOW", "rank": 1}]
        responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
        refund_lines = []
        recommended_refund_brl = 0.0
        resolution_actions = ["INFORM_CUSTOMER_REFUND_ETA"]
    elif order_status == "canceled" and captured_total > 0:
        primary_issue = "canceled_order_paid"
        case_status = "action_required"
        confidence = 0.95
        ranked_causes = [{"cause_code": "CANCELED_ORDER_CHARGED", "rank": 1}]
        responsible_parties = [{"party_type": "platform", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "CANCELED_ORDER_FULL_REFUND",
                "amount_brl": captured_total,
                "entity_id": order_id,
            }
        ]
        recommended_refund_brl = captured_total
        resolution_actions = ["ISSUE_FULL_REFUND", "NOTIFY_CUSTOMER"]
    elif order_status == "unavailable" and captured_total > 0:
        primary_issue = "unavailable_order_paid"
        case_status = "action_required"
        confidence = 0.95
        ranked_causes = [{"cause_code": "UNAVAILABLE_ORDER_CHARGED", "rank": 1}]
        responsible_parties = [{"party_type": "platform", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "UNAVAILABLE_ORDER_FULL_REFUND",
                "amount_brl": captured_total,
                "entity_id": order_id,
            }
        ]
        recommended_refund_brl = captured_total
        resolution_actions = ["ISSUE_FULL_REFUND", "NOTIFY_CUSTOMER"]
    else:
        # Check payment anomalies first if payments were retrieved
        dup_groups: dict[tuple[str | None, float], list[dict[str, Any]]] = defaultdict(list)
        for p in captured:
            dup_groups[(p.get("authorization_id"), round(float(p["payment_value"]), 2))].append(p)
        duplicate_extras = [
            extra
            for group in dup_groups.values()
            if len(group) >= 2
            for extra in group[1:]
        ]

        if duplicate_extras:
            primary_issue = "duplicate_charge"
            case_status = "action_required"
            confidence = 0.95
            ranked_causes = [{"cause_code": "DUPLICATE_PAYMENT_CAPTURE", "rank": 1}]
            responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
            refund_lines = [
                {
                    "reason_code": "DUPLICATE_CAPTURE_REFUND",
                    "amount_brl": round(float(p["payment_value"]), 2),
                    "entity_id": p["payment_reference"],
                }
                for p in duplicate_extras
            ]
            recommended_refund_brl = round(sum(line["amount_brl"] for line in refund_lines), 2)
            resolution_actions = [
                "REFUND_DUPLICATE_CAPTURE",
                "ESCALATE_PAYMENT_PROVIDER",
                "NOTIFY_CUSTOMER",
            ]
        elif items and round(captured_total - items_total, 2) > 0.01:
            overcharge = round(captured_total - items_total, 2)
            primary_issue = "payment_mismatch"
            case_status = "action_required"
            confidence = 0.95
            ranked_causes = [{"cause_code": "PAYMENT_OVERCHARGE", "rank": 1}]
            responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
            target_entity = captured[0]["payment_reference"] if len(captured) == 1 else order_id
            refund_lines = [
                {
                    "reason_code": "PAYMENT_OVERCHARGE_REFUND",
                    "amount_brl": overcharge,
                    "entity_id": target_entity,
                }
            ]
            recommended_refund_brl = overcharge
            resolution_actions = [
                "REFUND_OVERCHARGE_DIFFERENCE",
                "ESCALATE_PAYMENT_PROVIDER",
                "NOTIFY_CUSTOMER",
            ]
        elif len(captured) >= 2 and items and abs(captured_total - items_total) <= 0.01:
            primary_issue = "valid_split_payment"
            case_status = "no_action"
            confidence = 0.95
            ranked_causes = [{"cause_code": "VALID_SPLIT_PAYMENT", "rank": 1}]
            responsible_parties = [
                {"party_type": "customer", "party_id": order_data.get("customer_id")}
            ]
            refund_lines = []
            recommended_refund_brl = 0.0
            resolution_actions = ["EXPLAIN_SPLIT_PAYMENT_TO_CUSTOMER"]
        elif shipment_found or order_status == "delivered":
            del_raw = (
                shipment.get("delivered_at")
                if shipment_found
                else order_data.get("order_delivered_customer_date")
            )
            est_raw = (
                shipment.get("estimated_delivery_date")
                if shipment_found
                else None
            ) or order_data.get("order_estimated_delivery_date")
            del_date = _parse_date(del_raw)
            est_date = _parse_date(est_raw)

            if del_date is not None and est_date is not None:
                if del_date > est_date:
                    handed_raw = (
                        shipment.get("handed_to_carrier_at")
                        if shipment_found
                        else None
                    ) or order_data.get("order_delivered_carrier_date")
                    handed_dt = _parse_datetime(handed_raw)
                    limit_dts = [
                        dt
                        for i in items
                        if (dt := _parse_datetime(i.get("shipping_limit_date"))) is not None
                    ]
                    if handed_dt is not None and limit_dts:
                        latest_limit = max(limit_dts)
                        if handed_dt > latest_limit:
                            primary_issue = "late_delivery_seller"
                            ranked_causes = [{"cause_code": "LATE_SELLER_HANDOFF", "rank": 1}]
                            responsible_parties = (
                                [{"party_type": "seller", "party_id": sid} for sid in seller_ids[:5]]
                                if seller_ids
                                else [{"party_type": "seller", "party_id": None}]
                            )
                            resolution_actions = [
                                "ISSUE_FREIGHT_REFUND",
                                "NOTIFY_SELLER_SLA_BREACH",
                                "NOTIFY_CUSTOMER",
                            ]
                        else:
                            primary_issue = "late_delivery_logistics"
                            ranked_causes = [{"cause_code": "CARRIER_TRANSIT_DELAY", "rank": 1}]
                            responsible_parties = [
                                {
                                    "party_type": "logistics_provider",
                                    "party_id": shipment.get("carrier_id") if shipment_found else None,
                                }
                            ]
                            resolution_actions = [
                                "ISSUE_FREIGHT_REFUND",
                                "LOG_CARRIER_DELAY",
                                "NOTIFY_CUSTOMER",
                            ]
                        case_status = "action_required"
                        confidence = 0.9 if data_conflicts else 0.95
                        refund_lines = [
                            {
                                "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                                "amount_brl": freight_total,
                                "entity_id": order_id,
                            }
                        ]
                        recommended_refund_brl = freight_total
                else:
                    primary_issue = "unsupported_claim"
                    case_status = "no_action"
                    confidence = 0.9 if data_conflicts else 0.95
                    ranked_causes = [
                        {"cause_code": "CLAIM_CONTRADICTED_BY_EVIDENCE", "rank": 1}
                    ]
                    responsible_parties = [
                        {"party_type": "customer", "party_id": order_data.get("customer_id")}
                    ]
                    refund_lines = []
                    recommended_refund_brl = 0.0
                    resolution_actions = ["REJECT_UNSUPPORTED_CLAIM_WITH_EVIDENCE"]

    # 5. Policy agent consultation for the resolved issue
    topic = _topic_for_issue(primary_issue)
    if topic is not None:
        await _consult_policy_agent(session, topic, f"APPLY_{primary_issue.upper()}_POLICY")

    output = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": primary_issue,
            "case_status": case_status,
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": [order_id],
            "item_ids": item_ids[:20],
            "seller_ids": seller_ids[:20],
            "payment_references": payment_refs[:20],
            "shipment_ids": shipment_ids[:20],
        },
        "root_cause_analysis": {
            "ranked_causes": ranked_causes,
            "responsible_parties": responsible_parties,
        },
        "evidence_refs": list(dict.fromkeys(session.consumed_refs))[:30],
        "data_conflicts": data_conflicts[:5],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": round(recommended_refund_brl, 2),
            "refund_lines": refund_lines[:10],
        },
        "resolution_actions": resolution_actions[:8],
    }

    allowed_entities = {
        "order_ids": {order_id},
        "item_ids": set(item_ids),
        "seller_ids": set(seller_ids),
        "payment_references": set(payment_refs),
        "shipment_ids": set(shipment_ids),
    }
    return _verify_output(output, session, allowed_entities)
