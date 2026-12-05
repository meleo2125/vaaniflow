import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.tool_models import TOOL_MODELS

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts" / "tools.json").read_text(encoding="utf-8")
)
TOOLS = {tool["name"]: tool for pack in CONTRACT["packs"].values() for tool in pack["tools"]}


def test_models_cover_all_tools_and_input_fields() -> None:
    assert TOOL_MODELS.keys() == TOOLS.keys()
    for name, tool in TOOLS.items():
        input_model, _ = TOOL_MODELS[name]
        parameters = tool["parameters"]
        assert input_model.model_fields.keys() == parameters["properties"].keys()
        assert {
            field for field, info in input_model.model_fields.items() if info.is_required()
        } == set(parameters.get("required", []))


# The contract documents no `returns` for the Ops reads yet; these are the shapes the engine sends.
SAMPLE_DATA = {
    "list_pending_approvals": {"approvals": [], "total": 0},
    "get_order": {
        "order_id": "A-1000",
        "customer_id": "C-001",
        "customer_name": "Sharma General Store",
        "status": "confirmed",
        "total": 100,
        "lines": [{"sku_id": "SKU-ATTA-10", "qty": 1, "price": 100, "line_total": 100}],
        "placed_at": "2026-12-01T00:00:00+00:00",
    },
    "credit_exposure": {
        "customer_id": "C-001",
        "name": "Sharma General Store",
        "status": "active",
        "credit_limit": 40000,
        "outstanding": 33600,
        "available": 6400,
        "overdue": 0,
    },
}


@pytest.mark.parametrize("name", TOOLS)
def test_tool_result_envelopes(name: str) -> None:
    _, output = TOOL_MODELS[name]
    adapter = TypeAdapter(output)
    documented = TOOLS[name].get("returns", {}).get("data") or SAMPLE_DATA.get(name, {})
    success = {"ok": True, "code": "OK", "message": "Done", "data": documented}
    assert adapter.dump_python(adapter.validate_python(success), exclude_unset=True) == success
    assert "next" not in adapter.dump_python(adapter.validate_python(success))["data"]

    failure = {
        "ok": False,
        "code": "INVALID_STATE",
        "message": "Try again",
        "data": {"next": "Call readback first"},
    }
    assert adapter.dump_python(adapter.validate_python(failure), exclude_unset=True) == failure

    if documented:
        with pytest.raises(ValidationError):
            adapter.validate_python({**success, "data": {}})
    with pytest.raises(ValidationError):
        adapter.validate_python({**success, "data": {**documented, "next": 1}})


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("upsert_draft", {"customer_id": "C-001", "lines": []}),
        ("upsert_draft", {"customer_id": "C-001", "lines": [{"sku_id": "SKU-ATTA-10", "qty": 0}]}),
        ("edit_draft_line", {"sku_id": "SKU-ATTA-10", "qty": "2"}),
        ("edit_draft_line", {"sku_id": "SKU-ATTA-10", "qty": 2.0}),
        ("edit_draft_line", {"sku_id": "SKU-ATTA-10", "qty": True}),
        ("confirm_order", {"rep_confirmed": "true"}),
        ("request_approval", {"reason_code": "OUT_OF_STOCK"}),
        ("record_cod", {"order_id": "A-0901", "mode": "cash", "amount": 0}),
        ("undo_order", {"order_id": None}),
        ("validate_draft", {"session_id": "session-1"}),
    ],
)
def test_invalid_tool_inputs(name: str, payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TOOL_MODELS[name][0].model_validate(payload)


def test_optional_args_and_line_removal() -> None:
    assert TOOL_MODELS["undo_order"][0]().model_dump() == {}
    assert TOOL_MODELS["reject"][0].model_validate({"approval_id": "AP-0007"}).model_dump() == {
        "approval_id": "AP-0007"
    }
    payload = {"sku_id": "SKU-ATTA-10", "qty": 0}
    assert TOOL_MODELS["edit_draft_line"][0].model_validate(payload).model_dump() == payload


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"customer": {"query": "Sharma ji"}},
        {"customer": {"id": "C-001", "heard": "Sharma ji"}},
        {"items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}]},
        {"items": [{"sku": {"id": "SKU-ATTA-10", "heard": "das kilo atta"}, "qty": 5}]},
        {"items": [{"qty": 6}]},
        {"items": [{"line": "L1", "qty": 0}]},
        {"items": [{"line": "L1", "remove": True}]},
        {"customer": {"query": "Sharma"}, "items": [{"sku": {"query": "atta"}, "qty": 5}]},
    ],
)
def test_update_order_accepts_small_patches(payload: dict[str, object]) -> None:
    model = TOOL_MODELS["update_order"][0].model_validate(payload)
    assert model.model_dump() == payload


@pytest.mark.parametrize(
    "payload",
    [
        {"customer": {}},
        {"customer": {"id": "C-001"}},
        {"customer": {"heard": "Sharma ji"}},
        {"customer": {"query": ""}},
        {"customer": {"query": "Sharma", "extra": 1}},
        {"customer": {"query": None}},
        {"customer": None},
        {"items": []},
        {"items": [{}]},
        {"items": [{"sku": {"query": "atta"}, "qty": "5"}]},
        {"items": [{"sku": {"query": "atta"}, "qty": 5.0}]},
        {"items": [{"sku": {"query": "atta"}, "qty": True}]},
        {"items": [{"sku": {"query": "atta"}, "qty": -1}]},
        {"items": [{"sku": {"query": "atta"}, "qty": 5, "unit": "kg"}]},
        {"items": [{"qty": 5, "remove": "yes"}]},
        {"items": [{"remove": True}]},
        {"items": [{"sku": {"query": "atta"}, "price": 400}]},
        {"session_id": "s1"},
    ],
)
def test_update_order_rejects_malformed_patches(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TOOL_MODELS["update_order"][0].model_validate(payload)
