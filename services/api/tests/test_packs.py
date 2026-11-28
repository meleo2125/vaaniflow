import json
from pathlib import Path

import pytest

from app.packs import load_pack
from app.tool_models import TOOL_MODELS

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts" / "tools.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("pack_id", ["distributor_orders", "delivery_cod"])
def test_load_pack_registers_its_contract_tools(pack_id: str) -> None:
    pack = load_pack(pack_id)
    tools = CONTRACT["packs"][pack_id]["tools"]

    assert pack.id == pack_id
    assert list(pack.tools) == [tool["name"] for tool in tools]
    for tool in tools:
        declaration = pack.tools[tool["name"]]
        assert declaration.description == tool["description"]
        assert declaration.parameters == tool["parameters"]
        assert declaration.input_model is TOOL_MODELS[tool["name"]][0]


def test_load_distributor_policy_and_lexicon() -> None:
    pack = load_pack("distributor_orders")
    duplicate_rule = next(rule for rule in pack.validation_rules if rule.id == "P-DUP")
    assert duplicate_rule.tier == "T2"
    assert duplicate_rule.params == {"minutes": 30}
    assert pack.approval.timeout_minutes == 15
    assert pack.confidence.reask_below == 0.70
    assert "बोरी" in pack.lexicon["units"]["bag"]
    assert pack.lexicon["numbers"]["max_qty_per_line"] == 500


def test_load_delivery_policy_and_lexicon() -> None:
    pack = load_pack("delivery_cod")
    assert pack.persona == "driver"
    assert pack.confidence.read_back_always
    assert "காசு" in pack.lexicon["payment_modes"]["cash"]
    assert pack.ui.erp_pages == ["orders", "deliveries", "ledger"]
    assert [rule.tier for rule in pack.validation_rules if rule.id == "D-COD-MAX"] == ["T3"]


@pytest.mark.parametrize("pack_id", ["missing_pack", "../contracts", "ops_agent_text"])
def test_load_pack_rejects_unknown_pack(pack_id: str) -> None:
    with pytest.raises(ValueError, match="Unknown action pack"):
        load_pack(pack_id)
