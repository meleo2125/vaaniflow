"""Session-scoped order tools and versioned drafts for distributor orders."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import wraps
from time import monotonic
from typing import Concatenate
from zoneinfo import ZoneInfo

from firebase_admin.firestore import Client
from pydantic import ValidationError

from app.agent.evidence import is_affirmative, is_consent, is_undo_request
from app.connectors.firestore import ErpConnector, Record
from app.connectors.wa_text import Line, normalize_language, owner_request
from app.engine import approvals
from app.engine import query as data_query
from app.engine.catalog import Customer, Sku
from app.engine.claims import Claim, ClaimLedger
from app.engine.commit import commit_order, idempotency_key
from app.engine.confidence import SpeechEvidence
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import split_area, spoken_alias, tokens
from app.engine.policy import OrderPolicy
from app.engine.seed import SEED_SESSION
from app.engine.slate import WINDOW, Slate, SlateMerge, spoken_numbers
from app.engine.trace import TraceSink, best_effort, emit
from app.engine.undo import ALREADY_DISPATCHED, commit_undo, latest_confirmed
from app.engine.validate import OrderValidationData, evaluate_draft
from app.packs import ActionPack
from app.tool_models import (
    Ambiguity,
    ApprovalReason,
    AreaPendingData,
    AreaPendingInput,
    ConfirmOrderData,
    ConfirmOrderInput,
    CreditExposureData,
    CustomerInput,
    CustomerMatch,
    DescribeData,
    DescribeDataInput,
    DraftData,
    DraftOrderData,
    EditDraftLineInput,
    FindCustomerData,
    FindSkuData,
    GetOrderData,
    ListCustomersData,
    ListCustomersInput,
    OpenToolData,
    OrderInput,
    OrderLine,
    OrderRow,
    PendingApprovalRow,
    PendingApprovalsData,
    PendingRetailer,
    QueryData,
    QueryDataInput,
    ReadbackData,
    RecentOrdersData,
    RequestApprovalData,
    RequestApprovalInput,
    RetailerRow,
    SkuMatch,
    SlateCustomer,
    SlateLine,
    StockCheckData,
    StockRow,
    StoredOrderLine,
    ToolFailure,
    ToolResult,
    ToolSuccess,
    UndoOrderData,
    UndoOrderInput,
    UpdateOrderData,
    UpdateOrderInput,
    UpsertDraftInput,
)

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
        asked = {"args": args[0]} if args and isinstance(args[0], dict) else {}
        engine.emit_trace(engine.session_id, "tool_call", "agent", tool.__name__, "ok", 0, asked)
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
        # A replay of an old order (IDEMPOTENT_REPLAY) changes nothing, so it backs no claim.
        engine.claims.record(tool.__name__, ok=result.ok and result.code == "OK")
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
    approval_id: str | None = None
    # sku_id -> how the model worked out that line's quantity (D-79); the read-back says it.
    bases: dict[str, str] = field(default_factory=dict)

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
            approval_id=None,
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
        catalog: tuple[list[Record], list[Record]] | None = None,
        notify_owner: Callable[[str, str], str | None] | None = None,
        on_approval: Callable[[dict[str, object]], None] | None = None,
        language: str = "en",
    ) -> None:
        self.erp = erp
        # The rep screen's language: the WhatsApp messages about this session's orders use it.
        self.language = normalize_language(language)
        self.pack = pack
        self.session_id = session_id
        self.draft_id = draft_id
        self.route = route
        self.clock = clock
        self.emit_trace = best_effort(emit_trace)
        self.firestore = firestore
        self.rep_id = rep_id
        self.on_order_change = on_order_change
        self.policy = OrderPolicy(pack)
        self.catalog = catalog
        self.notify_owner = notify_owner
        self.on_approval = on_approval
        self.approval_offer: tuple[str, int, int] | None = None
        self.user_turns = 0
        # The order the rep was asked to undo and the rep turn it was asked on: (order_id, turn).
        self.undo_offer: tuple[str, int] | None = None
        self.undo_spent_turn: int | None = None
        self.draft: Draft | None = None
        self.slate = Slate()
        # The rep's last turns, tool call or not (D-82): the evidence window for update_order.
        self.heard: deque[SpeechEvidence] = deque(maxlen=WINDOW)
        self.committed_slate: tuple[str, Slate] | None = None
        self.replaces: str | None = None
        self.amending_customer: str | None = None
        self.last_version = 0
        self.slate_draft = False
        self.last_user_turn: tuple[datetime, str] | None = None
        # What the rep actually said on the latest turn, whether or not it was a confirmation.
        self.last_heard = ""
        self.claims = ClaimLedger()
        # The exact order whose unusual quantity the rep was asked to confirm, and the rep turn
        # it was asked on (draft_order): (customer_id, ((sku_id, qty), ...), turn).
        self.anomaly_asked: tuple[str, tuple[tuple[str, int], ...], int] | None = None

    def check_claim(self, text: str, turn_id: str | None) -> Claim | None:
        """Flag the first completion claim in the agent's words that no tool result supports."""
        claim = self.claims.unbacked(text)
        if claim is not None:
            self.emit_trace(
                self.session_id,
                "error",
                "rule",
                "claim_blocked",
                "error",
                0,
                {"kind": claim.kind, "phrase": claim.phrase, "turn_id": turn_id},
            )
        return claim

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

    def _build_draft(
        self, proposal: dict[str, object], evidence: SpeechEvidence, version: int
    ) -> Draft | ToolFailure:
        """Check an order's ids and quantities against the ERP and price it at master prices."""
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
        return Draft(
            id=self.draft_id,
            version=version,
            customer_id=args.customer_id,
            lines=lines,
            customer_evidence=evidence,
            sku_evidence=dict.fromkeys(ids, evidence),
            qty_evidence=dict.fromkeys(ids, evidence),
        )

    @_traced
    def upsert_draft(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[DraftData]:
        built = self._build_draft(
            proposal, evidence, 1 if self.draft is None else self.draft.version + 1
        )
        if isinstance(built, ToolFailure):
            return built
        self.draft = built
        return self._draft_result(built)

    @_traced
    def draft_order(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[DraftOrderData]:
        """The whole order in one call: check it, price it and, when it is clean, read it back.

        Ids come from the ERP, so what the transcript heard is a note and never a veto. The
        order still commits only after the read-back, a later rep turn and, for T2, approval.
        """
        current = self.draft
        version = max(current.version if current else 0, self.last_version) + 1
        built = self._build_draft(proposal, evidence, version)
        if isinstance(built, ToolFailure):
            return built
        if self.replaces and built.customer_id != self.amending_customer:
            self.replaces = self.amending_customer = None  # a different retailer is a new order
        unchanged = (
            current is not None
            and current.customer_id == built.customer_id
            and [(ln.sku_id, ln.qty) for ln in current.lines]
            == [(ln.sku_id, ln.qty) for ln in built.lines]
        )
        signature = (
            built.customer_id,
            tuple(sorted((line.sku_id, line.qty) for line in built.lines)),
        )
        repeated = self._quantity_confirmed(built, signature)
        if unchanged:
            assert current is not None
            self.draft = replace(current, repeated_anomalies=current.repeated_anomalies | repeated)
        else:
            self._supersede_approval()
            self.slate_draft = True
            # An undo of this order restores the retailer, so the next order can amend it.
            self.slate.customer_id = built.customer_id
            self.draft = replace(built, repeated_anomalies=repeated)
        checked = self.validate_draft(evidence=evidence, advisory=True)
        if not checked.ok:
            return checked
        draft = self.draft
        assert draft is not None and draft.validation is not None
        validation = draft.validation
        if validation.low_confidence_slots and (
            self.anomaly_asked is None or self.anomaly_asked[:2] != signature
        ):
            self.anomaly_asked = (*signature, self.user_turns)
        approved = validation.requires_approval and self._approved(draft)
        clean = not validation.blocked and (not validation.requires_approval or approved)
        if not clean and draft.readback_version is not None:
            # Blocked, or now needs an approval it has not got: the earlier read-back is void.
            self.draft = draft = replace(draft, readback_version=None, readback_at=None)
        self.undo_offer = None
        self.approval_offer = None
        if (
            validation.requires_approval
            and not validation.blocked
            and not validation.low_confidence_slots
            and draft.approval_id is None
        ):
            self.approval_offer = (draft.id, draft.version, self.user_turns)
        notes = self._transcript_notes(draft, validation.unheard) if evidence.transcript else []
        speak = None
        if clean and not validation.low_confidence_slots:
            if draft.readback_version == draft.version:
                speak = self._readback_text(draft)
            else:
                readback = self.readback()
                speak = readback.data.speak if readback.ok else None
                draft = self.draft or draft
        customer = self.erp.get_customer(draft.customer_id)
        assert customer is not None
        return ToolSuccess[DraftOrderData](
            ok=True,
            code="OK",
            message="Order checked.",
            data=DraftOrderData(
                draft_id=draft.id,
                version=draft.version,
                state="readback_pending" if speak else "validated",
                customer=SlateCustomer(
                    customer_id=draft.customer_id, name=Customer.model_validate(customer).name
                ),
                lines=draft.lines,
                total=draft.total,
                credit=validation.credit,
                issues=validation.issues,
                requires_approval=validation.requires_approval,
                blocked=validation.blocked,
                speak=speak,
                notes=notes or None,
                confirm_quantity=[
                    line.name
                    for line in draft.lines
                    if line.sku_id
                    in {s.sku_id for s in validation.low_confidence_slots if s.slot == "qty"}
                ]
                or None,
                next=(
                    "Speak the speak field exactly, ask 'Confirm karun?' and wait for the rep."
                    if speak
                    else validation.next
                ),
            ),
        )

    def _quantity_confirmed(
        self, draft: Draft, signature: tuple[str, tuple[tuple[str, int], ...]]
    ) -> frozenset[str]:
        """Lines whose unusual quantity the rep has confirmed: this exact order, resent after a
        later rep turn that says yes or says the quantity again. Noise or a no does not count."""
        asked = self.anomaly_asked
        if asked is None or asked[:2] != signature or self.user_turns <= asked[2]:
            return frozenset()
        said = self.last_heard
        numbers = spoken_numbers(said, self.pack)
        if not (is_affirmative(said) or is_consent(said)):
            return frozenset(line.sku_id for line in draft.lines if line.qty in numbers)
        return frozenset(line.sku_id for line in draft.lines)

    def _transcript_notes(self, draft: Draft, slots: list) -> list[str]:
        """Say which words the transcript did not back; the trace keeps it for the metrics."""
        names = {line.sku_id: line.name for line in draft.lines}
        customer = self.erp.get_customer(draft.customer_id)
        retailer = str(customer["name"]) if customer else "the retailer"
        prefix = "The transcript did not clearly contain"
        notes = [
            f"{prefix} {retailer}."
            if slot.slot == "customer"
            else f"{prefix} {names.get(slot.sku_id, 'a product')}."
            for slot in slots
        ]
        if notes:
            self.emit_trace(
                self.session_id,
                "policy",
                "rule",
                "transcript_mismatch",
                "warn",
                0,
                {"slots": [slot.model_dump(mode="json") for slot in slots]},
            )
        return notes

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
        self.draft = draft.edited(
            lines=lines,
            sku_evidence=sku_evidence,
            qty_evidence=qty_evidence,
            bases={sku: text for sku, text in draft.bases.items() if sku != args.sku_id},
        )
        return self._draft_result(self.draft)

    @_traced
    def validate_draft(
        self, *, evidence: SpeechEvidence | None = None, advisory: bool = False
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
            advisory=advisory,
        )
        if self.draft is not draft:
            return _failure("INVALID_STATE", "The draft changed during validation. Validate again.")
        if evaluated is None or evaluated[0].version != draft.version:
            self._supersede_approval(draft)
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

    def hear(self, evidence: SpeechEvidence) -> None:
        """Remember one of the rep's own turns, whether or not the model calls a tool on it."""
        if evidence.transcript and not (self.heard and self.heard[-1].turn_id == evidence.turn_id):
            self.heard.append(evidence)

    def record_user_turn(
        self, final_transcript: str, *, heard: str | None = None, junk: bool = False
    ) -> None:
        """Record a final input turn from the trusted session, outside model tool calls.

        `final_transcript` is what may confirm an order: the gateways pass "" unless the turn is a
        yes to a shown read-back. `heard` is the rep's real words, for the quantity check."""
        self.user_turns += 1
        if junk and self.undo_offer is not None:
            # An unclear turn holds no words, so the rep's next real turn still answers the offer.
            self.undo_offer = (self.undo_offer[0], self.undo_offer[1] + 1)
        self.last_user_turn = (self.clock(), final_transcript.strip())
        self.last_heard = (final_transcript if heard is None else heard).strip()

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
        if draft.validation.requires_approval and not self._approved(draft):
            return _failure("APPROVAL_PENDING", *_CONFIRM_ERRORS["APPROVAL_PENDING"])
        speak = self._readback_text(draft)
        if speak is None:
            return _failure("NOT_FOUND", "The draft customer could not be found.")
        self.draft = replace(draft, readback_version=draft.version, readback_at=self.clock())
        return ToolSuccess[ReadbackData](
            ok=True,
            code="OK",
            message="Read the draft back to the rep.",
            data=ReadbackData(
                draft_id=draft.id,
                version=draft.version,
                speak=speak,
                next="Speak the read-back, ask 'Confirm karun?' and wait for the rep.",
            ),
        )

    def _approved(self, draft: Draft) -> bool:
        """True only if Firestore holds an approved approval for exactly this draft version."""
        if draft.approval_id is None or self.firestore is None:
            return False
        approval = approvals.get_approval(self.firestore, draft.approval_id)
        return bool(
            approval
            and approval["status"] == "approved"
            and approval["draft_id"] == draft.id
            and approval["draft_version"] == draft.version
        )

    @_traced
    def request_approval(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[RequestApprovalData]:
        try:
            args = RequestApprovalInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use one approval reason code.")
        draft = self.draft
        validation = draft.validation if draft else None
        if (
            draft is None
            or validation is None
            or not validation.requires_approval
            or validation.blocked
            or validation.low_confidence_slots
        ):
            return _failure("INVALID_STATE", "This draft does not need owner approval.")
        if self.firestore is None or self.rep_id is None:
            return _failure("INTERNAL_ERROR", "Order storage is unavailable.")
        offer = self.approval_offer
        # A repeat of a request already made for this version needs no new yes (idempotent).
        # Otherwise the yes must be the very next turn after the question.
        if draft.approval_id is None and (
            offer is None
            or offer[:2] != (draft.id, draft.version)
            or self.user_turns != offer[2] + 1
            or not is_consent(evidence.transcript or "")
        ):
            return _failure(
                "NO_USER_CONFIRMATION",
                "The rep has not agreed to ask the owner.",
                "Call update_order with no changes, ask 'Owner se approval maangu?' "
                "and wait for the rep's direct yes.",
            )
        self.approval_offer = None
        code, approval_id, order_id = approvals.request_approval(
            self.firestore,
            draft,
            self.policy,
            session_id=self.session_id,
            rep_id=self.rep_id,
            reason=args.reason_code,
            now=self.clock(),
            order_key=idempotency_key(self.session_id, draft.id, draft.version),
            language=self.language,
        )
        if approval_id is None:
            messages = {
                "OUT_OF_STOCK": "Available stock has changed.",
                "CUSTOMER_ON_HOLD": "The retailer is on hold.",
                "SKU_DISCONTINUED": "An item is discontinued.",
            }
            return _failure(
                code, messages.get(code, "Approval cannot be requested for this draft.")
            )
        self.draft = replace(draft, approval_id=approval_id)
        if code == "OK":
            if self.on_approval is not None:
                approvals.listen(approval_id, self.on_approval)
            sent = self._send_owner_request(
                approval_id, order_id or "", self.draft, args.reason_code
            )
        else:
            sent = (approvals.get_approval(self.firestore, approval_id) or {}).get("sent_via")
        status = (approvals.get_approval(self.firestore, approval_id) or {}).get(
            "status", "pending"
        )
        self.emit_trace(
            self.session_id,
            "human_gate",
            "human",
            "request_approval",
            "gate",
            0,
            {"approval_id": approval_id, "reason": args.reason_code, "sent_via": sent},
        )
        self._hand_over(draft)
        return ToolSuccess[RequestApprovalData](
            ok=True,
            code=code,
            message="The owner has been asked."
            if status == "pending"
            else f"Approval is {status}.",
            data=RequestApprovalData(
                approval_id=approval_id,
                status=status,
                sent_via="whatsapp" if sent == "whatsapp" else "erp",
                next=(
                    "Tell the rep the owner has been asked and the answer will arrive here."
                    if sent == "whatsapp"
                    else "Tell the rep the WhatsApp message could not be sent; the owner can "
                    "approve in the ERP screen."
                ),
            ),
        )

    def _send_owner_request(
        self, approval_id: str, order_id: str, draft: Draft, reason: ApprovalReason
    ) -> str:
        """Ask the owner on WhatsApp. A failed send leaves the approval pending in the ERP."""
        assert self.firestore is not None
        validation = draft.validation
        assert validation is not None
        customer = Customer.model_validate(self.erp.get_customer(draft.customer_id))
        codes = {issue.code for issue in validation.issues}
        reasons = [reason] if not (reason == "QTY_ANOMALY" and reason not in codes) else []
        if "DUPLICATE_SUSPECTED" in codes:
            reasons.append("DUPLICATE_SUSPECTED")
        credit = validation.credit
        text = owner_request(
            self.language,
            approval_id=approval_id,
            order_id=order_id,
            customer=customer.name,
            lines=[
                Line(line.name, line.qty, line.unit, line.line_total, draft.bases.get(line.sku_id))
                for line in draft.lines
            ],
            total=draft.total,
            reasons=reasons,
            projected=credit.projected,
            limit=credit.limit,
            rep=self.rep_id or "",
        )
        wa_message_id = None
        if self.notify_owner is not None:
            try:
                wa_message_id = self.notify_owner(approval_id, text)
            except Exception as error:
                logger.warning("Owner WhatsApp send failed (%s)", type(error).__name__)
        approvals.record_delivery(self.firestore, approval_id, wa_message_id)
        return "whatsapp" if wa_message_id else "erp"

    def _hand_over(self, draft: Draft) -> None:
        """The owner now holds this order. The rep's next words start a new one."""
        self.anomaly_asked = None
        self.undo_offer = None
        self.approval_offer = None
        self.slate = Slate()
        self.replaces = None
        self.last_version, self.draft, self.slate_draft = draft.version, None, False

    def _supersede_approval(self, draft: Draft | None = None) -> None:
        """A new draft version needs its own approval; withdraw the old one and its reservation."""
        draft = draft or self.draft
        old = draft.approval_id if draft else None
        if old and self.firestore is not None:
            approvals.unlisten(old)
            code = approvals.cancel_approval(self.firestore, old, now=self.clock())
            if code not in ("OK", "ALREADY_RESOLVED"):
                logger.warning("Approval %s could not be withdrawn (%s)", old, code)

    def close(self) -> None:
        """End of session: an unfinished approval must not keep stock reserved."""
        self._supersede_approval()

    @staticmethod
    def _reask(draft: Draft, slots: list) -> str | None:
        """Tell the model what to ask when the rep's words did not back a line (D-80)."""
        names = {line.sku_id: line.name for line in draft.lines}
        wanted = sorted({names[s.sku_id] for s in slots if s.sku_id in names})
        if not wanted:
            return None
        return (
            f"I could not match what the rep said to {' and '.join(wanted)}. Ask the rep to repeat "
            "the product and quantity in one short sentence, then call update_order with exactly "
            "what they say. A bare yes does not confirm this."
        )

    def _readback_text(self, draft: Draft) -> str | None:
        customer = self.erp.get_customer(draft.customer_id)
        if customer is None:
            return None
        name = Customer.model_validate(customer).name
        items = ", ".join(
            f"{line.qty} {line.unit} {line.name}"
            + (
                f" (calculated from {draft.bases[line.sku_id]})"
                if line.sku_id in draft.bases
                else ""
            )
            for line in draft.lines
        )
        return f"{name}: {items}, total Rs {draft.total:,}."

    def _catalog(self) -> tuple[list[Record], list[Record]]:
        if self.catalog is not None:
            return self.catalog
        return self.erp.list_customers(), self.erp.list_skus()

    @_traced
    def list_customers(
        self, proposal: dict[str, object] | None = None
    ) -> ToolResult[ListCustomersData]:
        """Read only: one short page of retailers, today's route first. No money figures."""
        try:
            page = ListCustomersInput.model_validate(proposal or {})
        except ValidationError:
            return _failure(
                "INVALID_STATE",
                "Use a limit from 1 to 10 and an offset of 0 or more.",
            )
        records = sorted(
            self.erp.list_customers(),
            key=lambda record: (record.get("route") != self.route, str(record["name"])),
        )
        end = page.offset + page.limit
        rows = [
            RetailerRow(
                customer_id=str(record["customer_id"]),
                name=str(record["name"]),
                on_route_today=record.get("route") == self.route,
                status=str(record.get("status", "active")),
            )
            for record in records[page.offset : end]
        ]
        more = end < len(records)
        data = ListCustomersData(customers=rows, total=len(records), has_more=more)
        if more:
            data = data.model_copy(
                update={
                    "next": f"{len(records) - end} more. Call list_customers with offset {end} "
                    "only if the rep asks for more."
                }
            )
        return ToolSuccess[ListCustomersData](
            ok=True,
            code="OK",
            message=f"{len(rows)} of {len(records)} retailers.",
            data=data,
        )

    @_traced
    def area_pending(
        self, proposal: dict[str, object] | None = None
    ) -> ToolResult[AreaPendingData]:
        """Read only: who in one area the rep has not yet handled today. No money figures."""
        try:
            asked = AreaPendingInput.model_validate(proposal or {})
        except ValidationError:
            return _failure("INVALID_STATE", "Pass the area as the rep said it.")
        retailers = [row for row in self.erp.list_customers() if row.get("area")]
        areas = sorted({str(row["area"]) for row in retailers})
        area, _ = split_area(self.pack, tokens(asked.area), areas, name_needed=False)
        if area is None:
            return _failure(
                "NOT_FOUND",
                "No retailers in that area.",
                "Ask the rep which area. Areas: " + ", ".join(areas[:5]) + ".",
            )
        # Today runs from midnight in India. History loaded with the seed is not a visit.
        local = self.clock().astimezone(ZoneInfo("Asia/Kolkata"))
        since = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        pending, handled = [], []
        for row in sorted(
            (row for row in retailers if row["area"] == area),
            key=lambda row: (row.get("route") != self.route, str(row["name"])),
        ):
            orders = self.erp.list_recent_orders(str(row["customer_id"]), since)
            if any(
                order["status"] not in ("rejected", "undone")
                and order.get("session_id") != SEED_SESSION
                for order in orders
            ):
                handled.append(str(row["name"]))
            else:
                pending.append(
                    PendingRetailer(
                        customer_id=str(row["customer_id"]),
                        name=str(row["name"]),
                        address=str(row.get("address", "")),
                        status=str(row.get("status", "active")),
                    )
                )
        return ToolSuccess[AreaPendingData](
            ok=True,
            code="OK",
            message=f"{len(pending)} retailers in {area} not handled today.",
            data=AreaPendingData(
                area=area,
                pending=pending[:10],
                handled_today=handled,
                total_pending=len(pending),
            ),
        )

    @_traced
    def describe_data(self, proposal: dict[str, object] | None = None) -> ToolResult[DescribeData]:
        """Read only: which things can be asked about with query_data, and their fields."""
        try:
            asked = DescribeDataInput.model_validate(proposal or {})
            data = data_query.describe(asked.entity)
        except ValidationError:
            return _failure("INVALID_STATE", "Pass an entity name, or nothing for all of them.")
        except data_query.QueryError as error:
            return _failure("INVALID_STATE", error.message, error.hint)
        return ToolSuccess[DescribeData](ok=True, code="OK", message="Fields read.", data=data)

    @_traced
    def query_data(self, proposal: dict[str, object] | None = None) -> ToolResult[QueryData]:
        """Read only: one structured question over retailers, orders or products (D-94)."""
        try:
            asked = QueryDataInput.model_validate(proposal or {})
            data = data_query.run(
                asked, erp=self.erp, pack=self.pack, now=self.clock(), route=self.route
            )
        except ValidationError:
            return _failure(
                "INVALID_STATE",
                "That request is malformed.",
                "Call describe_data for the entities and fields, then send entity, where, "
                "select, order_by, limit (1 to 10) as in the schema.",
            )
        except data_query.QueryError as error:
            return _failure("INVALID_STATE", error.message, error.hint)
        except (OverflowError, KeyError, TypeError, ValueError):
            return _failure(
                "INVALID_STATE", "That question could not be answered from the records."
            )
        return ToolSuccess[QueryData](ok=True, code="OK", message=f"{data.total} found.", data=data)

    @_traced
    def stock_check(self, query: str) -> ToolResult[StockCheckData]:
        """Read only: units available now (stock minus reserved) for the best matching products."""
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken product name.")
        catalog = {record["sku_id"]: record for record in self.erp.list_skus()}
        resolution = resolve_entity(
            self.pack,
            "sku",
            query,
            [Candidate.from_catalog(record, "sku_id") for record in catalog.values()],
            NO_RESOLUTION_CONTEXT,
        )
        if not resolution.ranked:
            return _failure("NOT_FOUND", "No product matches.", resolution.next)
        rows = [
            StockRow(
                sku_id=match.candidate.id,
                name=str(catalog[match.candidate.id]["name"]),
                unit=catalog[match.candidate.id]["unit"],
                available=int(catalog[match.candidate.id]["stock"])
                - int(catalog[match.candidate.id].get("reserved", 0)),
                price=int(catalog[match.candidate.id]["price"]),
                status=str(catalog[match.candidate.id].get("status", "active")),
            )
            for match in resolution.ranked[:3]
        ]
        return ToolSuccess[StockCheckData](
            ok=True, code="OK", message="Stock read.", data=StockCheckData(matches=rows)
        )

    @_traced
    def credit_exposure(self, proposal: dict[str, object]) -> ToolResult[CreditExposureData]:
        """Read only: a retailer's credit limit, outstanding and overdue amounts."""
        try:
            args = CustomerInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use a customer ID such as C-001.")
        row = self.erp.get_customer(args.customer_id)
        if row is None:
            return _failure("NOT_FOUND", "No customer has that ID.")
        limit, outstanding = int(row["credit_limit"]), int(row["outstanding"])
        return ToolSuccess[CreditExposureData](
            ok=True,
            code="OK",
            message="Credit read.",
            data=CreditExposureData(
                customer_id=args.customer_id,
                name=str(row["name"]),
                status=str(row.get("status", "active")),
                credit_limit=limit,
                outstanding=outstanding,
                available=limit - outstanding,
                overdue=int(row.get("overdue", 0)),
            ),
        )

    @_traced
    def get_order(self, proposal: dict[str, object]) -> ToolResult[GetOrderData]:
        """Read only: one order with its lines, status and approval."""
        try:
            args = OrderInput.model_validate(proposal)
        except ValidationError:
            return _failure("INVALID_STATE", "Use an order ID such as A-1042.")
        order = self.erp.get_order(args.order_id)
        if order is None:
            return _failure("NOT_FOUND", "No order has that ID.")
        try:
            customer = self.erp.get_customer(str(order["customer_id"])) or {}
            approval_id = order.get("approval_id")
            data = GetOrderData(
                order_id=args.order_id,
                customer_id=str(order["customer_id"]),
                customer_name=str(customer.get("name", order["customer_id"])),
                status=order["status"],
                total=int(order["total"]),
                lines=[
                    StoredOrderLine.model_validate(
                        {k: v for k, v in dict(line).items() if k in StoredOrderLine.model_fields}
                    )
                    for line in order["lines"]
                ],
                placed_at=order["created_at"].isoformat(),
                approval_id=str(approval_id) if approval_id else None,
            )
        except (KeyError, AttributeError, TypeError, ValueError, ValidationError):
            return _failure("INVALID_STATE", "That order record is incomplete.")
        return ToolSuccess[GetOrderData](ok=True, code="OK", message="Order read.", data=data)

    @_traced
    def list_pending_approvals(
        self, proposal: dict[str, object]
    ) -> ToolResult[PendingApprovalsData]:
        """Read only: approvals waiting for the owner, oldest first, at most 20."""
        if proposal:
            return _failure("INVALID_STATE", "This tool takes no arguments.")
        rows = self.erp.list_pending_approvals()
        shown: list[PendingApprovalRow] = []
        for row in sorted(rows, key=lambda r: str(r.get("created_at", "")))[:20]:
            try:
                order = self.erp.get_order(str(row["order_id"]))
                customer = self.erp.get_customer(str(row["customer_id"])) or {}
                shown.append(
                    PendingApprovalRow(
                        approval_id=str(row["approval_id"]),
                        order_id=str(row["order_id"]),
                        customer_id=str(row["customer_id"]),
                        customer_name=str(customer.get("name", row["customer_id"])),
                        reason_code=str(row["reason_code"]),
                        order_total=int(order["total"]) if order else None,
                        requested_at=row["created_at"].isoformat(),
                    )
                )
            except (KeyError, AttributeError, TypeError, ValueError, ValidationError):
                continue  # a malformed record is left out of the list, not reported as zero
        return ToolSuccess[PendingApprovalsData](
            ok=True,
            code="OK",
            message=f"{len(rows)} approvals waiting.",
            data=PendingApprovalsData(approvals=shown, total=len(rows)),
        )

    @_traced
    def recent_orders(self, query: str) -> ToolResult[RecentOrdersData]:
        """Read only: one retailer's latest orders from the last 30 days."""
        if not isinstance(query, str):
            return _failure("INVALID_STATE", "Use a spoken retailer name.")
        today = self.clock().date()
        resolution = resolve_entity(
            self.pack,
            "customer",
            query,
            [Candidate.from_catalog(r, "customer_id") for r in self.erp.list_customers()],
            ResolutionContext(route=self.route, day=today, route_day=today),
        )
        if not resolution.ranked:
            return _failure("NOT_FOUND", "No customer matches.", resolution.next)
        if resolution.decision != "proceed":
            return ToolSuccess[RecentOrdersData](
                ok=True,
                code="AMBIGUOUS",
                message="The retailer needs clarification.",
                data=RecentOrdersData(orders=[], next=resolution.next),
            )
        top = resolution.ranked[0].candidate
        since = self.clock() - timedelta(days=30)
        newest = sorted(
            self.erp.list_recent_orders(top.id, since),
            key=lambda order: order["created_at"],
            reverse=True,
        )[:5]
        return ToolSuccess[RecentOrdersData](
            ok=True,
            code="OK",
            message=f"{len(newest)} recent orders.",
            data=RecentOrdersData(
                customer_id=top.id,
                name=top.name,
                orders=[
                    OrderRow(
                        order_id=str(order["order_id"]),
                        status=order["status"],
                        total=int(order["total"]),
                        placed_at=order["created_at"].isoformat(),
                    )
                    for order in newest
                ],
            ),
        )

    @_traced
    def update_order(
        self,
        proposal: dict[str, object],
        *,
        evidence: SpeechEvidence = NO_SPEECH,
    ) -> ToolResult[UpdateOrderData]:
        """Merge one small patch into the session slate, then check and read back when complete."""
        try:
            patch = UpdateOrderInput.model_validate(proposal)
        except ValidationError:
            return _failure(
                "INVALID_STATE",
                "Send the retailer and items as spoken. An ID needs the words heard with it.",
            )
        customers, skus = self._catalog()
        today = self.clock().date()
        context = ResolutionContext(route=self.route, day=today, route_day=today)

        def merge() -> None:
            if self.heard:
                self.slate.turns.clear()
                self.slate.turns.extend(self.heard)
            SlateMerge(self.slate, self.pack, customers, skus, context, evidence).apply(patch)

        merge()
        if self.replaces and patch.customer and self.slate.customer_id != self.amending_customer:
            # A different retailer is a new order: drop the restored lines and the link.
            self.slate, self.replaces = Slate(), None
            merge()
        return ToolSuccess[UpdateOrderData](
            ok=True,
            code="OK",
            message="Order updated.",
            data=self._settle(customers, skus, evidence),
        )

    def _settle(
        self, customers: list[Record], skus: list[Record], evidence: SpeechEvidence
    ) -> UpdateOrderData:
        slate = self.slate
        sku_rows = {str(row["sku_id"]): Sku.model_validate(row) for row in skus}
        names = {str(row["customer_id"]): str(row["name"]) for row in customers}
        lines: list[SlateLine] = []
        missing: list[str] = []
        ambiguous: list[Ambiguity] = []
        asks: list[str] = []
        if slate.customer_id is None and slate.customer_options:
            options = [names[option] for option in slate.customer_options]
            ambiguous.append(Ambiguity(slot="customer", options=options))
            asks.append(f"which retailer, {' or '.join(options)}")
        elif slate.customer_id is None:
            missing.append("customer")
            asks.append("the retailer name")
        if not slate.lines:
            missing.append("items")
            asks.append("which items and how many")
        if slate.unplaced:
            options = [
                f"{line.key} {sku_rows[line.sku_id].name}"
                for line in slate.lines
                if line.sku_id is not None
            ]
            ambiguous.append(Ambiguity(slot="line", options=options))
            asks.append(f"which item that quantity is for, {' or '.join(options)}")
        for line in slate.lines:
            sku = sku_rows.get(line.sku_id) if line.sku_id else None
            status = line.status()
            lines.append(
                SlateLine(
                    line=line.key,
                    sku_id=line.sku_id,
                    name=sku.name if sku else None,
                    qty=line.qty,
                    unit=sku.unit if sku else None,
                    price=sku.price if sku else None,
                    line_total=sku.price * line.qty if sku and line.qty is not None else None,
                    basis=line.basis,
                    status=status,
                )
            )
            if status == "ambiguous":
                options = [sku_rows[option].name for option in line.options]
                ambiguous.append(Ambiguity(slot=line.key, options=options))
                if len(options) == 1:
                    asks.append(
                        f"a yes or no: is it {options[0]}? On a yes call update_order with an "
                        "empty patch"
                    )
                else:
                    asks.append(f"which product, {' or '.join(options)}")
            elif status == "not_found":
                missing.append(f"{line.key}.sku")
                asks.append("the product name again")
            elif status == "missing_qty" and sku is not None:
                missing.append(f"{line.key}.qty")
                asks.append(f"the quantity of {sku.name}")
            elif status == "unbound_qty" and sku is not None:
                missing.append(f"{line.key}.qty")
                if line.unbound == "unit":
                    asks.append(f"the quantity of {sku.name} in {sku.unit}")
                elif line.unbound == "limit":
                    asks.append(f"a smaller quantity of {sku.name}")
                else:
                    asks.append(f"the quantity of {sku.name} again")
        customer = (
            SlateCustomer(customer_id=slate.customer_id, name=names[slate.customer_id])
            if slate.customer_id
            else None
        )
        total = sum(line.line_total or 0 for line in lines)
        data = UpdateOrderData(
            draft_id=self.draft_id,
            version=self.draft.version if self.draft else 0,
            state="collecting",
            customer=customer,
            lines=lines,
            total=total,
            missing=missing,
            ambiguous=ambiguous,
        )
        if asks:
            return data.model_copy(update={"next": f"Ask the rep only for {'; '.join(asks)}."})
        return self._complete(data, sku_rows, evidence)

    def _complete(
        self, data: UpdateOrderData, sku_rows: dict[str, Sku], evidence: SpeechEvidence
    ) -> UpdateOrderData:
        slate = self.slate
        assert slate.customer_id is not None
        order_lines = []
        sku_evidence: dict[str, SpeechEvidence] = {}
        qty_evidence: dict[str, SpeechEvidence] = {}
        for line in slate.lines:
            assert line.sku_id is not None and line.qty is not None
            order_lines.append(sku_rows[line.sku_id].order_line(line.sku_id, line.qty))
            sku_evidence[line.sku_id] = line.sku_turn or evidence
            heard = line.qty_turn or evidence
            qty_evidence[line.sku_id] = replace(
                heard, quantities={line.sku_id: line.qty} if line.qty_assigned else {}
            )
        current = self.draft
        unchanged = (
            current is not None
            and current.customer_id == slate.customer_id
            and [(ln.sku_id, ln.qty) for ln in current.lines]
            == [(ln.sku_id, ln.qty) for ln in order_lines]
        )
        heard_now = {
            line.sku_id: line.qty
            for line in slate.lines
            if line.qty_turn
            and line.qty_turn.turn_id == evidence.turn_id
            and line.qty_assigned
            and line.sku_id
            and line.qty is not None
        }
        reheard = bool(heard_now)
        checked = replace(evidence, quantities=heard_now)
        if not unchanged:
            self._supersede_approval()
            self.slate_draft = True
            self.draft = Draft(
                id=self.draft_id,
                version=max(current.version if current else 0, self.last_version) + 1,
                customer_id=slate.customer_id,
                lines=order_lines,
                customer_evidence=slate.customer_turn or evidence,
                sku_evidence=sku_evidence,
                qty_evidence=qty_evidence,
                bases={ln.sku_id: ln.basis for ln in slate.lines if ln.sku_id and ln.basis},
            )
            self.validate_draft(evidence=checked)
        elif reheard:
            self.validate_draft(evidence=checked)
        draft = self.draft
        assert draft is not None
        validation = draft.validation
        if validation is None:
            return data.model_copy(update={"next": "Add the missing details."})
        self.approval_offer = None
        if (
            validation.requires_approval
            and not validation.blocked
            and not validation.low_confidence_slots
            and draft.approval_id is None
        ):
            self.approval_offer = (draft.id, draft.version, self.user_turns)
        speak = None
        if (
            (not unchanged or reheard)
            and validation.tier == "T1"
            and not validation.low_confidence_slots
            and not validation.requires_approval
        ):
            readback = self.readback()
            speak = readback.data.speak if readback.ok else None
            draft = self.draft or draft
        elif draft.readback_version == draft.version:
            speak = self._readback_text(draft)
        return data.model_copy(
            update={
                "version": draft.version,
                "state": "readback_pending" if speak else "validated",
                "credit": validation.credit,
                "issues": validation.issues,
                "low_confidence_slots": [
                    slot.model_dump(mode="json") for slot in validation.low_confidence_slots
                ],
                "requires_approval": validation.requires_approval,
                "blocked": validation.blocked,
                "speak": speak,
                "next": (
                    "Speak the speak field exactly, ask 'Confirm karun?' and wait for the rep."
                    if speak
                    else self._reask(draft, validation.low_confidence_slots) or validation.next
                ),
            }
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
            replaces=self.replaces,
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
            # The next order starts on a clean slate. An undo of this order restores it.
            self.committed_slate = (data.order_id, self.slate)
            self.anomaly_asked = None
            self.undo_offer = None
            self.slate = Slate()
            self.replaces = None
            if self.slate_draft:
                # The next order is a new draft: keep its version moving so no key repeats.
                self.last_version, self.draft, self.slate_draft = draft.version, None, False
            self._order_changed("confirm_order", data.order_id, data.status, start)
        message = "The order is confirmed."
        if code == "IDEMPOTENT_REPLAY" and data.status == "confirmed":
            # A retry after an error that hit after the commit: the key holds this session's own
            # draft, so the order really is placed, and the claim guard must agree (D-100).
            self.claims.status = "placed"
            self.emit_trace(
                self.session_id,
                "commit",
                "rule",
                "confirm_order",
                "ok",
                0,
                {"order_id": data.order_id, "status": data.status, "replay": True},
            )
        if code == "IDEMPOTENT_REPLAY":
            message = f"The existing order's current status is {data.status.replace('_', ' ')}."
        return ToolSuccess[ConfirmOrderData](
            ok=True,
            code=code,
            message=message,
            data=data,
        )

    @_traced
    def request_undo(self, heard: str) -> ToolResult[UndoOrderData]:
        """Undo on the rep's own words. A plain "cancel this" undoes the newest order when it is
        still confirmed. Anything else (both, a name, a question, a newer order that cannot be
        undone) gets one offer, and only the rep's very next turn, a yes, undoes that order.
        One rep turn undoes at most one order. A yes with no offer undoes nothing."""
        if self.firestore is None:
            return _failure("INTERNAL_ERROR", "Order storage is unavailable.")
        offer, self.undo_offer = self.undo_offer, None
        said = heard.strip()
        if self.undo_spent_turn == self.user_turns:
            return _failure(
                "NO_USER_CONFIRMATION",
                "An order was already undone on this turn.",
                "Tell the rep it is done. Ask again for any other order.",
            )
        found = latest_confirmed(self.firestore, self.session_id)
        if is_undo_request(said) and found is not None and found[3]:
            return self._undo_on_turn({"order_id": found[0]})
        yes = is_affirmative(said)
        if yes and offer is not None and self.user_turns == offer[1] + 1:
            return self._undo_on_turn({"order_id": offer[0]})
        if not said or is_consent(said) and not yes:
            return _failure(
                "NO_USER_CONFIRMATION",
                "The rep has not asked to undo an order.",
                "Ask which order to undo. Do not say anything is cancelled.",
            )
        if found is None:
            return _failure("NOT_FOUND", "No confirmed order in this session can be undone.")
        order_id, total, name, _ = found
        self.undo_offer = (order_id, self.user_turns)
        return _failure(
            "NO_USER_CONFIRMATION",
            "Undo is not confirmed yet.",
            f"Ask the rep: undo order {order_id} for {name}, Rs {total:,}? Wait for a direct "
            "yes on their next turn, then call undo_order again. Only one order is undone per "
            "yes. Do not say it is cancelled until undo_order succeeds.",
        )

    def _undo_on_turn(self, proposal: dict[str, object]) -> ToolResult[UndoOrderData]:
        result = self.undo_order(proposal, own_session_only=True)
        if result.ok:
            self.undo_spent_turn = self.user_turns
        return result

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
        self.anomaly_asked = None
        self.undo_offer = None
        idle = not (self.slate.customer_id or self.slate.customer_options or self.slate.lines)
        if idle and self.committed_slate and self.committed_slate[0] == data.order_id:
            self.slate = self.committed_slate[1]
            self.replaces, self.amending_customer = data.order_id, self.slate.customer_id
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
