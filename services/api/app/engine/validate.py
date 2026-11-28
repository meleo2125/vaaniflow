"""Refresh master data and validate a draft without committing an order."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from app.connectors.firestore import ErpConnector, Record
from app.engine.catalog import Customer, Sku
from app.engine.confidence import (
    ConfidenceSlot,
    SpeechEvidence,
    agreement,
    confidence_score,
    entity_signal,
    heard_quantity,
    history_signal,
)
from app.engine.matching import Match, rank_customers, rank_skus, spoken_alias
from app.engine.policy import OrderPolicy, Tier, highest_tier
from app.packs import ActionPack
from app.tool_models import DraftTotals, ValidateDraftData

if TYPE_CHECKING:
    from app.engine.drafts import Draft


class OrderValidationData(ValidateDraftData):
    low_confidence_slots: list[ConfidenceSlot]

    @property
    def tier(self) -> Tier:
        return highest_tier(self.issues)


def _entity(
    evidence: SpeechEvidence,
    name: str,
    aliases: list[str],
) -> str | None:
    return spoken_alias(evidence.transcript, name, aliases) if evidence.transcript else None


def _score(
    pack: ActionPack,
    evidence: SpeechEvidence,
    matches: list[Match],
    field: str,
    entity_id: str,
    *,
    heard: bool,
    history: float = 0.7,
) -> float:
    return confidence_score(
        pack.confidence,
        entity_signal(matches, field, entity_id),
        agreement(evidence, matched=heard),
        history,
        evidence.snr_db,
    )


def _confidence_slots(
    draft: Draft,
    pack: ActionPack,
    customer: Customer,
    skus: dict[str, Sku],
    customers_catalog: list[Record],
    skus_catalog: list[Record],
    route: int | None,
    max_qty: int,
) -> list[ConfidenceSlot]:
    evidence = draft.customer_evidence
    alias = _entity(evidence, customer.name, customer.aliases)
    customers = rank_customers(pack, customers_catalog, alias, route) if alias else []
    slots = [
        ConfidenceSlot(
            slot="customer",
            confidence=_score(
                pack,
                evidence,
                customers,
                "customer_id",
                draft.customer_id,
                heard=alias is not None,
            ),
        )
    ]
    for line in draft.lines:
        sku_id = line.sku_id
        sku = skus[sku_id]
        evidence = draft.sku_evidence[sku_id]
        alias = _entity(evidence, sku.name, sku.aliases)
        matches = rank_skus(pack, skus_catalog, alias) if alias else []
        slots.append(
            ConfidenceSlot(
                slot="sku",
                sku_id=sku_id,
                confidence=_score(
                    pack,
                    evidence,
                    matches,
                    "sku_id",
                    sku_id,
                    heard=alias is not None,
                ),
            )
        )
        evidence = draft.qty_evidence[sku_id]
        heard = bool(evidence.transcript and heard_quantity(evidence.transcript, line.qty, max_qty))
        slots.append(
            ConfidenceSlot(
                slot="qty",
                sku_id=sku_id,
                confidence=_score(
                    pack,
                    evidence,
                    matches,
                    "sku_id",
                    sku_id,
                    heard=heard,
                    history=history_signal(line.qty, customer.avg_line_qty_by_sku.get(sku_id)),
                ),
            )
        )
    return slots


def evaluate_draft(
    draft: Draft,
    erp: ErpConnector,
    pack: ActionPack,
    policy: OrderPolicy,
    now: datetime,
    route: int | None,
    evidence: SpeechEvidence | None,
) -> tuple[Draft, OrderValidationData] | None:
    # These reads are independent. Ranking and issuing rule results stay ordered.
    with ThreadPoolExecutor() as executor:
        customers = executor.submit(erp.list_customers)
        skus = executor.submit(erp.list_skus)
        orders = executor.submit(
            erp.list_recent_orders,
            draft.customer_id,
            now - policy.duplicate_window,
        )
        customers_catalog, skus_catalog, recent_orders = (
            customers.result(),
            skus.result(),
            orders.result(),
        )

    customer_row = next(
        (row for row in customers_catalog if row["customer_id"] == draft.customer_id), None
    )
    sku_index = {row["sku_id"]: row for row in skus_catalog}
    if customer_row is None or any(line.sku_id not in sku_index for line in draft.lines):
        return None
    customer = Customer.model_validate(customer_row)
    master = {line.sku_id: Sku.model_validate(sku_index[line.sku_id]) for line in draft.lines}
    # P-PRICE always uses the current master price, including during revalidation.
    lines = [master[line.sku_id].order_line(line.sku_id, line.qty) for line in draft.lines]
    if lines != draft.lines:
        draft = draft.edited(lines=lines)
    credit, issues = policy.check(customer, lines, master, recent_orders, now)
    tier = highest_tier(issues)
    anomalies = {issue.sku_id for issue in issues if issue.code == "QTY_ANOMALY"}
    draft = _record_repeats(draft, anomalies, evidence, policy.max_qty, master)
    pending_reasks = anomalies - draft.repeated_anomalies
    confidence = _confidence_slots(
        draft,
        pack,
        customer,
        master,
        customers_catalog,
        skus_catalog,
        route,
        policy.max_qty,
    )
    reask = [
        slot
        for slot in confidence
        if slot.confidence < pack.confidence.reask_below
        or (slot.slot == "qty" and slot.sku_id in pending_reasks)
    ]
    if tier == "T3":
        hint = "Explain the blocking issues before making any further changes."
    elif reask:
        hint = "Re-ask only the listed slots before proceeding."
    elif tier == "T2":
        hint = "Explain the issues and ask the rep whether to seek owner approval."
    else:
        hint = "Call readback before asking for confirmation."
    data = OrderValidationData(
        state="validated",
        totals=DraftTotals(order_total=sum(line.line_total for line in lines)),
        credit=credit,
        issues=issues,
        low_confidence_slots=reask,
        requires_approval=tier == "T2",
        blocked=tier == "T3",
        next=hint,
    )
    return replace(draft, validation=data), data


def _record_repeats(
    draft: Draft,
    anomalies: set[str | None],
    evidence: SpeechEvidence | None,
    max_qty: int,
    master: dict[str, Sku],
) -> Draft:
    previous = draft.validation
    if not evidence or not evidence.turn_id or not evidence.transcript or not previous:
        return draft
    if previous.blocked:
        return draft
    asked = {slot.sku_id for slot in previous.low_confidence_slots if slot.slot == "qty"}
    asked &= {issue.sku_id for issue in previous.issues if issue.code == "QTY_ANOMALY"}
    repeated = {
        line.sku_id
        for line in draft.lines
        if line.sku_id in asked & anomalies
        and (original := draft.qty_evidence[line.sku_id].turn_id)
        and original != evidence.turn_id
        and heard_quantity(evidence.transcript, line.qty, max_qty)
    }
    if len(repeated) > 1:
        repeated = {
            sku_id
            for sku_id in repeated
            if spoken_alias(evidence.transcript, master[sku_id].name, master[sku_id].aliases)
        }
        if len(repeated) != 1:
            return draft
    return replace(
        draft,
        repeated_anomalies=draft.repeated_anomalies | repeated,
        qty_evidence={**draft.qty_evidence, **dict.fromkeys(repeated, evidence)},
    )
