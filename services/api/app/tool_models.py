"""Typed arguments and results for the frozen tool declarations."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.json_schema import SkipJsonSchema

type PositiveInt = Annotated[int, Field(gt=0)]
type NonNegativeInt = Annotated[int, Field(ge=0)]
type ApprovalReason = Literal["CREDIT_LIMIT_EXCEEDED", "ORDER_VALUE_HIGH", "QTY_ANOMALY"]
type Unit = Literal["bag", "case", "carton"]
type OrderStatus = Literal[
    "pending_approval", "confirmed", "rejected", "undone", "delivered", "delivery_failed"
]
type ApprovalStatus = Literal["pending", "approved", "rejected"]
type DraftState = Literal[
    "collecting",
    "validated",
    "awaiting_approval",
    "approved",
    "readback_pending",
    "committed",
    "cancelled",
]


class ToolModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


def _is_none(value: object) -> bool:
    return value is None


class ToolInput(ToolModel):
    @field_validator("*", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit optional arguments instead of passing null")
        return value


class QueryInput(ToolInput):
    query: str


class CustomerInput(ToolInput):
    customer_id: str


class OrderInput(ToolInput):
    order_id: str


class ApprovalInput(ToolInput):
    approval_id: str


class DraftLineInput(ToolInput):
    sku_id: str
    qty: PositiveInt


class UpsertDraftInput(CustomerInput):
    lines: Annotated[list[DraftLineInput], Field(min_length=1)]


class EditDraftLineInput(ToolInput):
    sku_id: str
    qty: NonNegativeInt


class RequestApprovalInput(ToolInput):
    reason_code: ApprovalReason


class ConfirmOrderInput(ToolInput):
    rep_confirmed: bool


class UndoOrderInput(ToolInput):
    order_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class FindDeliveryInput(ToolInput):
    order_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    customer_query: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class ShortLine(ToolInput):
    sku_id: str
    qty_delivered: NonNegativeInt


class ConfirmDeliveryInput(OrderInput):
    short_lines: list[ShortLine] | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    note: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class RecordCodInput(OrderInput):
    amount: PositiveInt
    mode: Literal["cash", "upi"]


class ReportDeliveryExceptionInput(OrderInput):
    reason: Literal["absent", "damaged", "refused", "short"]
    note: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class RescheduleDeliveryInput(OrderInput):
    when: Literal["today_later", "tomorrow", "day_after"]


class RejectInput(ApprovalInput):
    reason: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class ToolData(ToolModel):
    next: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)

    @field_validator("next", mode="before")
    @classmethod
    def reject_null_instruction(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit next when there is no instruction")
        return value


class OpenToolData(ToolData):
    """Errors and tools whose payload fields are unspecified by the contract."""

    model_config = ConfigDict(extra="allow")


class CustomerMatch(ToolModel):
    customer_id: str
    name: str
    route: int
    score: float
    on_route_today: bool


class SkuMatch(ToolModel):
    sku_id: str
    name: str
    unit: Unit
    price: int
    score: float


class FindCustomerData(ToolData):
    matches: list[CustomerMatch]
    needs_disambiguation: bool


class FindSkuData(ToolData):
    matches: list[SkuMatch]
    needs_disambiguation: bool


class OrderLine(ToolModel):
    sku_id: str
    name: str
    qty: PositiveInt
    unit: Unit
    price: int
    line_total: int


class DraftData(ToolData):
    draft_id: str
    version: int
    state: DraftState
    lines: list[OrderLine]
    total: int


class DraftTotals(ToolModel):
    order_total: int


class DraftCredit(ToolModel):
    limit: int
    outstanding: int
    projected: int


class ValidationIssue(ToolModel):
    code: str
    tier: Literal["T0", "T1", "T2", "T3"]
    message: str
    sku_id: str | None = Field(default=None, exclude_if=_is_none)
    substitute_sku_id: str | None = Field(default=None, exclude_if=_is_none)


class ValidateDraftData(ToolData):
    state: DraftState
    totals: DraftTotals
    credit: DraftCredit
    issues: list[ValidationIssue]
    low_confidence_slots: list[object]
    requires_approval: bool
    blocked: bool


class RequestApprovalData(ToolData):
    approval_id: str
    status: ApprovalStatus
    sent_via: Literal["whatsapp", "erp"]


class ReadbackData(ToolData):
    draft_id: str
    version: int
    speak: str


class ConfirmOrderData(ToolData):
    order_id: str
    status: Literal["confirmed"]
    total: int


class UndoOrderData(ToolData):
    order_id: str
    status: Literal["undone"]


class OrderStatusData(ToolData):
    order_id: str
    status: OrderStatus
    approval: ApprovalStatus | None


class ResultEnvelope(ToolModel):
    code: str
    message: str


class ToolSuccess[DataT: ToolData](ResultEnvelope):
    ok: Literal[True]
    data: DataT


class ToolFailure(ResultEnvelope):
    ok: Literal[False]
    data: OpenToolData


type ToolResult[DataT: ToolData] = Annotated[
    ToolSuccess[DataT] | ToolFailure, Field(discriminator="ok")
]


TOOL_MODELS: dict[str, tuple[type[ToolInput], object]] = {
    "find_customer": (QueryInput, ToolResult[FindCustomerData]),
    "find_sku": (QueryInput, ToolResult[FindSkuData]),
    "upsert_draft": (UpsertDraftInput, ToolResult[DraftData]),
    "edit_draft_line": (EditDraftLineInput, ToolResult[DraftData]),
    "validate_draft": (ToolInput, ToolResult[ValidateDraftData]),
    "request_approval": (RequestApprovalInput, ToolResult[RequestApprovalData]),
    "readback": (ToolInput, ToolResult[ReadbackData]),
    "confirm_order": (ConfirmOrderInput, ToolResult[ConfirmOrderData]),
    "undo_order": (UndoOrderInput, ToolResult[UndoOrderData]),
    "get_order_status": (OrderInput, ToolResult[OrderStatusData]),
    "find_delivery": (FindDeliveryInput, ToolResult[OpenToolData]),
    "confirm_delivery": (ConfirmDeliveryInput, ToolResult[OpenToolData]),
    "record_cod": (RecordCodInput, ToolResult[OpenToolData]),
    "report_delivery_exception": (ReportDeliveryExceptionInput, ToolResult[OpenToolData]),
    "reschedule_delivery": (RescheduleDeliveryInput, ToolResult[OpenToolData]),
    "list_pending_approvals": (ToolInput, ToolResult[OpenToolData]),
    "get_order": (OrderInput, ToolResult[OpenToolData]),
    "approve": (ApprovalInput, ToolResult[OpenToolData]),
    "reject": (RejectInput, ToolResult[OpenToolData]),
    "credit_exposure": (CustomerInput, ToolResult[OpenToolData]),
}
