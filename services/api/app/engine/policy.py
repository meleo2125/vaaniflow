"""Evaluate the distributor order rules against authoritative records."""

from datetime import datetime, timedelta
from typing import Literal

from app.connectors.firestore import Record
from app.engine.catalog import Customer, Sku
from app.packs import ActionPack
from app.tool_models import DraftCredit, OrderLine, ValidationIssue

type Tier = Literal["T0", "T1", "T2", "T3"]


class OrderPolicy:
    def __init__(self, pack: ActionPack) -> None:
        self.rules = {rule.id: rule for rule in pack.validation_rules}
        max_qty = pack.lexicon["numbers"]["max_qty_per_line"]
        if not isinstance(max_qty, int):
            raise ValueError("The order pack requires an integer max_qty_per_line")
        self.max_qty = max_qty
        self.duplicate_window = timedelta(minutes=self.rules["P-DUP"].params["minutes"])
        self.value_limit = self.rules["P-VALUE"].params["rupees"]
        self.history_multiple = self.rules["P-ANOM"].params["multiple"]

    def check(
        self,
        customer: Customer,
        lines: list[OrderLine],
        skus: dict[str, Sku],
        recent_orders: list[Record],
        now: datetime,
    ) -> tuple[DraftCredit, list[ValidationIssue]]:
        issues = []
        if customer.status != "active":
            issues.append(self._issue("P-HOLD", "CUSTOMER_ON_HOLD", "This retailer is on hold."))

        for line in lines:
            sku = skus[line.sku_id]
            if sku.status != "active":
                issues.append(
                    self._issue(
                        "P-DISC",
                        "SKU_DISCONTINUED",
                        "This item is discontinued.",
                        line.sku_id,
                        sku.substitute_sku_id,
                    )
                )
            available = sku.stock - sku.reserved
            if available < line.qty:
                issues.append(
                    self._issue(
                        "P-STOCK",
                        "OUT_OF_STOCK",
                        f"Available stock is {available}.",
                        line.sku_id,
                        sku.substitute_sku_id,
                    )
                )
            average = customer.avg_line_qty_by_sku.get(line.sku_id)
            if average is not None and line.qty > self.history_multiple * average:
                issues.append(
                    self._issue(
                        "P-ANOM",
                        "QTY_ANOMALY",
                        "This quantity exceeds the retailer's usual range.",
                        line.sku_id,
                    )
                )

        ids = set(skus)
        if any(self._is_duplicate(order, ids, now) for order in recent_orders):
            issues.append(
                self._issue(
                    "P-DUP",
                    "DUPLICATE_SUSPECTED",
                    "A recent order has the same items.",
                )
            )
        total = sum(line.line_total for line in lines)
        credit = DraftCredit(
            limit=customer.credit_limit,
            outstanding=customer.outstanding,
            projected=customer.outstanding + total,
        )
        if credit.projected > credit.limit:
            issues.append(
                self._issue(
                    "P-CREDIT",
                    "CREDIT_LIMIT_EXCEEDED",
                    f"Projected outstanding Rs {credit.projected:,} "
                    f"exceeds limit Rs {credit.limit:,}",
                )
            )
        if total > self.value_limit:
            issues.append(
                self._issue(
                    "P-VALUE",
                    "ORDER_VALUE_HIGH",
                    f"Order total exceeds Rs {self.value_limit:,}.",
                )
            )
        return credit, issues

    def _is_duplicate(self, order: Record, ids: set[str], now: datetime) -> bool:
        if order["status"] not in ("confirmed", "pending_approval"):
            return False
        created_at = order["created_at"]
        lines = order["lines"]
        assert isinstance(created_at, datetime) and isinstance(lines, list)
        return (
            now - self.duplicate_window <= created_at <= now
            and {line["sku_id"] for line in lines} == ids
        )

    def _issue(
        self,
        rule: str,
        code: str,
        message: str,
        sku_id: str | None = None,
        substitute: str | None = None,
    ) -> ValidationIssue:
        # P-STOCK gives T1 on success in YAML, but POLICY_RULES.md makes a shortage T3.
        tier = "T3" if rule == "P-STOCK" else self.rules[rule].tier
        return ValidationIssue(
            code=code,
            tier=tier,
            message=message,
            sku_id=sku_id,
            substitute_sku_id=substitute,
        )


def highest_tier(issues: list[ValidationIssue]) -> Tier:
    return max((issue.tier for issue in issues), default="T1")
