"""Session-scoped order tools and versioned drafts for distributor orders."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import wraps
from time import monotonic
from typing import Concatenate

from firebase_admin.firestore import Client
from pydantic import ValidationError

from app.connectors.firestore import ErpConnector
from app.engine.catalog import Customer, Sku
from app.engine.commit import commit_order
from app.engine.confidence import SpeechEvidence
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import spoken_alias
from app.engine.policy import OrderPolicy
from app.engine.trace import TraceActor, TraceKind, TraceStatus, emit
from app.engine.undo import ALREADY_DISPATCHED, commit_undo
from app.engine.validate import OrderValidationData, evaluate_draft
from app.packs import ActionPack
from app.tool_models import (
    ConfirmOrderData,
    ConfirmOrderInput,
    CustomerMatch,
    DraftData,
    EditDraftLineInput,
    FindCustomerData,
    FindSkuData,
    OpenToolData,
    OrderLine,
    ReadbackData,
    SkuMatch,
    ToolFailure,
    ToolResult,
    ToolSuccess,
    UndoOrderData,
    UndoOrderInput,
    UpsertDraftInput,
)

type TraceSink = Callable[
    [str, TraceKind, TraceActor, str, TraceStatus, int, dict[str, object]], str
]
NO_SPEECH = SpeechEvidence()
NO_RESOLUTION_CONTEXT = ResolutionContext()
logger = logging.getLogger(__name__)

_CONFIRM_ERRORS = {
    "READBACK_REQUIRED": ("The current draft needs a read-back.", "Call readback first"),
    "NO_USER_CONFIRMATION": (
        "There is no later rep confirmation.",
        "Ask 'Confirm karun?' and wait",
    ),
    "APPROVAL_PENDING": ("Owner approval is required.", "Wait for owner approval."),
    "OUT_OF_STOCK": ("Available stock has changed.", "Validate the draft again."),
    "CUSTOMER_ON_HOLD": ("The retailer is on hold.", None),
    "SKU_DISCONTINUED": ("An item is discontinued.", None),
    "NOT_FOUND": ("The customer or an item could not be found.", None),
    "INVALID_STATE": (
        "This draft cannot be confirmed.",
        "Check the current order or draft status.",
    ),
    "INTERNAL_ERROR": ("The order could not be verified.", None),
}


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
        firestore: Client | None = None,
        rep_id: str | None = None,
        on_order_change: Callable[[str, str], None] | None = None,
    ) -> None:
        self.erp = erp
        self.pack = pack
        self.session_id = session_id
        self.draft_id = draft_id
        self.route = route
        self.clock = clock
        self.emit_trace = emit_trace
        self.firestore = firestore
        self.rep_id = rep_id
        self.on_order_change = on_order_change
        self.policy = OrderPolicy(pack)
        self.draft: Draft | None = None
        self.last_user_turn: tuple[datetime, str] | None = None

    @_traced
    def find_customer(
        self,
        query: str,
        *,
        context: ResolutionContext | None = None,
    ) -> ToolResult[FindCustomerData]:
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken retailer name.")
        catalog = self.erp.list_customers()
        if context is None:
            today = self.clock().date()
            context = ResolutionContext(route=self.route, day=today, route_day=today)
        resolution = resolve_entity(
            self.pack,
            "customer",
            query,
            [Candidate.from_catalog(record, "customer_id") for record in catalog],
            context,
        )
        if not resolution.ranked:
            return _failure("NOT_FOUND", "No customer matches.", resolution.next)
        needs_choice = resolution.decision != "proceed"
        rows = [
            CustomerMatch.model_validate(
                {
                    "customer_id": match.candidate.id,
                    "name": match.candidate.name,
                    "route": match.candidate.route,
                    "score": match.text_score,
                    "on_route_today": match.on_route,
                }
            )
            for match in resolution.ranked
        ]
        return ToolSuccess[FindCustomerData](
            ok=True,
            code="AMBIGUOUS" if needs_choice else "OK",
            message="The retailer needs clarification." if needs_choice else "Customer found.",
            data=FindCustomerData(
                matches=rows,
                needs_disambiguation=needs_choice,
                next=resolution.next,
            ),
        )

    @_traced
    def find_sku(
        self,
        query: str,
        *,
        context: ResolutionContext = NO_RESOLUTION_CONTEXT,
    ) -> ToolResult[FindSkuData]:
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken product name.")
        catalog = {record["sku_id"]: record for record in self.erp.list_skus()}
        resolution = resolve_entity(
            self.pack,
            "sku",
            query,
            [Candidate.from_catalog(record, "sku_id") for record in catalog.values()],
            context,
        )
        if not resolution.ranked:
            return _failure("NOT_FOUND", "No product matches.", resolution.next)
        needs_choice = resolution.decision != "proceed"
        rows = [
            SkuMatch.model_validate(
                {
                    "sku_id": match.candidate.id,
                    "name": match.candidate.name,
                    "unit": catalog[match.candidate.id]["unit"],
                    "price": catalog[match.candidate.id]["price"],
                    "score": match.text_score,
                }
            )
            for match in resolution.ranked
        ]
        return ToolSuccess[FindSkuData](
            ok=True,
            code="AMBIGUOUS" if needs_choice else "OK",
            message="The product needs clarification." if needs_choice else "Product found.",
            data=FindSkuData(
                matches=rows,
                needs_disambiguation=needs_choice,
                next=resolution.next,
            ),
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
            raw_lines = proposal.get("lines") if isinstance(proposal, dict) else None
            if isinstance(raw_lines, list):
                missing = [
                    row["sku_id"]
                    for row in raw_lines
                    if isinstance(row, dict)
                    and row.get("qty") is None
                    and isinstance(row.get("sku_id"), str)
                    and self.erp.get_sku(row["sku_id"])
                ]
                if missing:
                    return ToolFailure(
                        ok=False,
                        code="INVALID_STATE",
                        message="A line is missing its quantity.",
                        data=OpenToolData(
                            missing_quantity_sku_ids=list(dict.fromkeys(missing)),
                            next="Ask the rep for the quantity of each listed item.",
                        ),
                    )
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
            if isinstance(proposal, dict) and proposal.get("qty") is None:
                return _failure(
                    "INVALID_STATE",
                    "The edited line is missing its quantity.",
                    "Ask the rep for the quantity of the item being edited.",
                )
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

    def record_user_turn(self, final_transcript: str) -> None:
        """Record a final input turn from the trusted session, outside model tool calls."""
        self.last_user_turn = (self.clock(), final_transcript.strip())

    @_traced
    def readback(self) -> ToolResult[ReadbackData]:
        draft = self.draft
        if draft is None or draft.validation is None or draft.validation.blocked:
            return _failure("INVALID_STATE", "Validate an eligible draft before read-back.")
        if draft.validation.low_confidence_slots:
            return _failure(
                "INVALID_STATE",
                "Some slots need clarification.",
                "Re-ask the flagged slots first.",
            )
        if draft.validation.requires_approval:
            return _failure("APPROVAL_PENDING", *_CONFIRM_ERRORS["APPROVAL_PENDING"])
        customer = self.erp.get_customer(draft.customer_id)
        if customer is None:
            return _failure("NOT_FOUND", "The draft customer could not be found.")
        name = Customer.model_validate(customer).name
        items = ", ".join(f"{line.qty} {line.unit} {line.name}" for line in draft.lines)
        self.draft = replace(draft, readback_version=draft.version, readback_at=self.clock())
        return ToolSuccess[ReadbackData](
            ok=True,
            code="OK",
            message="Read the draft back to the rep.",
            data=ReadbackData(
                draft_id=draft.id,
                version=draft.version,
                speak=f"{name}: {items}, total Rs {draft.total:,}.",
                next="Speak the read-back, ask 'Confirm karun?' and wait for the rep.",
            ),
        )

    @_traced
    def confirm_order(self, proposal: dict[str, object]) -> ToolResult[ConfirmOrderData]:
        try:
            args = ConfirmOrderInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use a boolean confirmation.")
        draft = self.draft
        if draft is None:
            return _failure("READBACK_REQUIRED", *_CONFIRM_ERRORS["READBACK_REQUIRED"])
        if self.firestore is None or self.rep_id is None:
            return _failure("INTERNAL_ERROR", "Order storage is unavailable.")
        start = monotonic()
        code, data = commit_order(
            self.firestore,
            draft,
            self.policy,
            session_id=self.session_id,
            rep_id=self.rep_id,
            now=self.clock(),
            rep_confirmed=args.rep_confirmed,
            last_user_turn=self.last_user_turn,
        )
        if data is None:
            if (
                code == "READBACK_REQUIRED"
                and draft.readback_version == draft.version
                and draft.readback_at is not None
            ):
                return _failure(
                    code,
                    "The order details changed.",
                    "Validate the draft again, then call readback.",
                )
            return _failure(code, *_CONFIRM_ERRORS[code])
        if code == "OK":
            self._order_changed("confirm_order", data.order_id, data.status, start)
        message = "The order is confirmed."
        if code == "IDEMPOTENT_REPLAY":
            message = f"The existing order's current status is {data.status.replace('_', ' ')}."
        return ToolSuccess[ConfirmOrderData](
            ok=True,
            code=code,
            message=message,
            data=data,
        )

    @_traced
    def undo_order(
        self, proposal: dict[str, object], *, own_session_only: bool = False
    ) -> ToolResult[UndoOrderData]:
        try:
            args = UndoOrderInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use an order ID or omit it.")
        if self.firestore is None:
            return _failure("INTERNAL_ERROR", "Order storage is unavailable.")
        start = monotonic()
        code, data = commit_undo(
            self.firestore,
            order_id=args.order_id,
            session_id=self.session_id,
            now=self.clock(),
            own_session_only=own_session_only,
        )
        if code == ALREADY_DISPATCHED:
            return _failure("UNDO_NOT_ALLOWED", "This order has already been dispatched.")
        if data is None:
            messages = {
                "NOT_FOUND": "The order or its records could not be found.",
                "UNDO_NOT_ALLOWED": "This order cannot be undone.",
                "INTERNAL_ERROR": "The reversal could not be verified.",
            }
            return _failure(code, messages[code])
        self._order_changed("undo_order", data.order_id, data.status, start)
        return ToolSuccess[UndoOrderData](
            ok=True, code="OK", message="The order was undone.", data=data
        )

    def _order_changed(self, tool: str, order_id: str, status: str, start: float) -> None:
        self.emit_trace(
            self.session_id,
            "commit",
            "rule",
            tool,
            "ok",
            int((monotonic() - start) * 1000),
            {"order_id": order_id, "status": status},
        )
        if self.on_order_change is not None:
            try:
                self.on_order_change(order_id, status)
            except Exception as error:
                logger.warning("Order publisher failed for %s (%s)", order_id, type(error).__name__)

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
