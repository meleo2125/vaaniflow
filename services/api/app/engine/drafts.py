"""Session-scoped order tools and versioned drafts for distributor orders."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import wraps
from time import monotonic
from typing import Concatenate

from pydantic import ValidationError

from app.connectors.firestore import ErpConnector
from app.engine.catalog import Customer, Sku
from app.engine.confidence import SpeechEvidence
from app.engine.matching import ambiguous, rank_customers, rank_skus, spoken_alias
from app.engine.policy import OrderPolicy
from app.engine.trace import TraceActor, TraceKind, TraceStatus, emit
from app.engine.validate import OrderValidationData, evaluate_draft
from app.packs import ActionPack
from app.tool_models import (
    CustomerMatch,
    DraftData,
    EditDraftLineInput,
    FindCustomerData,
    FindSkuData,
    OpenToolData,
    OrderLine,
    SkuMatch,
    ToolFailure,
    ToolResult,
    ToolSuccess,
    UpsertDraftInput,
)

type TraceSink = Callable[
    [str, TraceKind, TraceActor, str, TraceStatus, int, dict[str, object]], str
]
NO_SPEECH = SpeechEvidence()


def _failure(code: str, message: str, hint: str | None = None) -> ToolFailure:
    data = OpenToolData(next=hint) if hint is not None else OpenToolData()
    return ToolFailure(ok=False, code=code, message=message, data=data)


def _traced[**P, R](
    tool: Callable[Concatenate[OrderEngine, P], R],
) -> Callable[Concatenate[OrderEngine, P], R]:
    @wraps(tool)
    def run(engine: OrderEngine, /, *args: P.args, **kwargs: P.kwargs) -> R:
        start = monotonic()
        engine.emit_trace(engine.session_id, "tool_call", "agent", tool.__name__, "ok", 0, {})
        result = tool(engine, *args, **kwargs)
        assert isinstance(result, (ToolSuccess, ToolFailure))
        engine.emit_trace(
            engine.session_id,
            "tool_result",
            "rule",
            tool.__name__,
            "ok" if result.ok else "warn",
            int((monotonic() - start) * 1000),
            {"code": result.code},
        )
        return result

    return run


@dataclass
class Draft:
    id: str
    version: int
    customer_id: str
    lines: list[OrderLine]
    customer_evidence: SpeechEvidence
    sku_evidence: dict[str, SpeechEvidence]
    qty_evidence: dict[str, SpeechEvidence]
    validation: OrderValidationData | None = None
    repeated_anomalies: frozenset[str] = frozenset()
    readback_version: int | None = None
    readback_at: datetime | None = None
    approved_version: int | None = None

    @property
    def total(self) -> int:
        return sum(line.line_total for line in self.lines)

    def edited(self, **changes: object) -> Draft:
        return replace(
            self,
            version=self.version + 1,
            validation=None,
            repeated_anomalies=frozenset(),
            readback_version=None,
            readback_at=None,
            approved_version=None,
            **changes,
        )


class OrderEngine:
    """Run one trusted session's order tools with its assigned route and clock."""

    def __init__(
        self,
        erp: ErpConnector,
        pack: ActionPack,
        *,
        session_id: str,
        draft_id: str,
        route: int | None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        emit_trace: TraceSink = emit,
    ) -> None:
        self.erp = erp
        self.pack = pack
        self.session_id = session_id
        self.draft_id = draft_id
        self.route = route
        self.clock = clock
        self.emit_trace = emit_trace
        self.policy = OrderPolicy(pack)
        self.draft: Draft | None = None

    @_traced
    def find_customer(self, query: str) -> ToolResult[FindCustomerData]:
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken retailer name.")
        matches = rank_customers(self.pack, self.erp.list_customers(), query, self.route)
        if not matches:
            return _failure(
                "NOT_FOUND", "No customer matches.", "Ask the rep for the retailer name."
            )
        needs_choice = ambiguous(matches)
        rows = [
            CustomerMatch.model_validate(
                {
                    "customer_id": match.record["customer_id"],
                    "name": match.record["name"],
                    "route": match.record["route"],
                    "score": match.score,
                    "on_route_today": match.on_route,
                }
            )
            for match in matches
        ]
        hint = (
            "Ask which of the returned customer matches the rep meant."
            if needs_choice
            else "Proceed with the top match, do not ask which store"
        )
        return ToolSuccess[FindCustomerData](
            ok=True,
            code="AMBIGUOUS" if needs_choice else "OK",
            message="Multiple customers match." if needs_choice else "Customer found.",
            data=FindCustomerData(matches=rows, needs_disambiguation=needs_choice, next=hint),
        )

    @_traced
    def find_sku(self, query: str) -> ToolResult[FindSkuData]:
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken product name.")
        matches = rank_skus(self.pack, self.erp.list_skus(), query)
        if not matches:
            return _failure("NOT_FOUND", "No product matches.", "Ask the rep for the product name.")
        needs_choice = ambiguous(matches)
        rows = [
            SkuMatch.model_validate(
                {
                    "sku_id": match.record["sku_id"],
                    "name": match.record["name"],
                    "unit": match.record["unit"],
                    "price": match.record["price"],
                    "score": match.score,
                }
            )
            for match in matches
        ]
        hint = (
            "Ask which of the returned product matches the rep meant."
            if needs_choice
            else "Proceed with the top product match."
        )
        return ToolSuccess[FindSkuData](
            ok=True,
            code="AMBIGUOUS" if needs_choice else "OK",
            message="Multiple products match." if needs_choice else "Product found.",
            data=FindSkuData(matches=rows, needs_disambiguation=needs_choice, next=hint),
        )

    @_traced
    def upsert_draft(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[DraftData]:
        try:
            args = UpsertDraftInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use a customer ID, product IDs and whole quantities.")
        ids = {line.sku_id for line in args.lines}
        if len(ids) != len(args.lines):
            return _failure("INVALID_STATE", "Use one quantity per product in the draft.")
        if any(line.qty > self.policy.max_qty for line in args.lines):
            return _failure("INVALID_STATE", "A quantity exceeds the pack's per-line limit.")
        customer = self.erp.get_customer(args.customer_id)
        if customer is None:
            return _failure("NOT_FOUND", "The draft customer could not be found.")
        Customer.model_validate(customer)
        lines = []
        for line in args.lines:
            row = self.erp.get_sku(line.sku_id)
            if row is None:
                return _failure("NOT_FOUND", "A draft product could not be found.")
            lines.append(Sku.model_validate(row).order_line(line.sku_id, line.qty))
        self.draft = Draft(
            id=self.draft_id,
            version=1 if self.draft is None else self.draft.version + 1,
            customer_id=args.customer_id,
            lines=lines,
            customer_evidence=evidence,
            sku_evidence=dict.fromkeys(ids, evidence),
            qty_evidence=dict.fromkeys(ids, evidence),
        )
        return self._draft_result(self.draft)

    @_traced
    def edit_draft_line(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[DraftData]:
        draft = self.draft
        if draft is None:
            return _failure("INVALID_STATE", "No draft is open.")
        try:
            args = EditDraftLineInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use a product ID and a whole quantity.")
        if args.qty > self.policy.max_qty:
            return _failure("INVALID_STATE", "A quantity exceeds the pack's per-line limit.")
        if args.sku_id not in draft.sku_evidence:
            return _failure("NOT_FOUND", "The product is not in the draft.")
        sku_evidence = draft.sku_evidence.copy()
        qty_evidence = draft.qty_evidence.copy()
        if args.qty == 0:
            del sku_evidence[args.sku_id]
            del qty_evidence[args.sku_id]
            lines = [line for line in draft.lines if line.sku_id != args.sku_id]
        else:
            row = self.erp.get_sku(args.sku_id)
            if row is None:
                return _failure("NOT_FOUND", "The draft product could not be found.")
            sku = Sku.model_validate(row)
            if evidence.transcript and spoken_alias(evidence.transcript, sku.name, sku.aliases):
                sku_evidence[args.sku_id] = evidence
            qty_evidence[args.sku_id] = evidence
            updated = sku.order_line(args.sku_id, args.qty)
            lines = [updated if line.sku_id == args.sku_id else line for line in draft.lines]
        self.draft = draft.edited(lines=lines, sku_evidence=sku_evidence, qty_evidence=qty_evidence)
        return self._draft_result(self.draft)

    @_traced
    def validate_draft(
        self, *, evidence: SpeechEvidence | None = None
    ) -> ToolResult[OrderValidationData]:
        draft = self.draft
        if draft is None or not draft.lines:
            return _failure("INVALID_STATE", "Add at least one item before validation.")
        start = monotonic()
        evaluated = evaluate_draft(
            draft,
            self.erp,
            self.pack,
            self.policy,
            self.clock(),
            self.route,
            evidence,
        )
        if self.draft is not draft:
            return _failure("INVALID_STATE", "The draft changed during validation. Validate again.")
        if evaluated is None:
            self.draft = draft.edited()
            return _failure("NOT_FOUND", "The draft customer or a product could not be found.")
        self.draft, data = evaluated
        self.emit_trace(
            self.session_id,
            "policy",
            "rule",
            "validate_draft",
            {"T0": "ok", "T1": "ok", "T2": "gate", "T3": "warn"}[data.tier],
            int((monotonic() - start) * 1000),
            {"tier": data.tier, "issues": [issue.code for issue in data.issues]},
        )
        return ToolSuccess[OrderValidationData](
            ok=True, code="OK", message="Draft checked.", data=data
        )

    @staticmethod
    def _draft_result(draft: Draft) -> ToolSuccess[DraftData]:
        return ToolSuccess[DraftData](
            ok=True,
            code="OK",
            message="Draft updated.",
            data=DraftData(
                draft_id=draft.id,
                version=draft.version,
                state="collecting",
                lines=draft.lines,
                total=draft.total,
                next="Call validate_draft." if draft.lines else "Ask the rep which items to add.",
            ),
        )
