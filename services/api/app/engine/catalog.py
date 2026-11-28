"""Strict projections of the master data used to calculate drafts."""

from pydantic import BaseModel, ConfigDict, Field

from app.tool_models import OrderLine, Unit


class Customer(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str
    aliases: list[str]
    route: int
    status: str
    credit_limit: int
    outstanding: int
    avg_line_qty_by_sku: dict[str, float] = Field(default_factory=dict)


class Sku(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str
    aliases: list[str]
    unit: Unit
    price: int
    stock: int
    reserved: int
    status: str
    substitute_sku_id: str | None = None

    def order_line(self, sku_id: str, qty: int) -> OrderLine:
        return OrderLine(
            sku_id=sku_id,
            name=self.name,
            unit=self.unit,
            qty=qty,
            price=self.price,
            line_total=self.price * qty,
        )
