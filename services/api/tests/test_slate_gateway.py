"""Typed gateway acceptance for docs/voice_cases VC-001 and VC-002 on the slate tools."""

import pytest
from google.genai import types

from app.agent.live import live_config
from app.agent.prompt import build_prompt, catalog_block
from app.connectors.firestore import FirestoreConnector
from app.packs import load_pack
from tests.test_text_gateway import ATTA, ScriptedLive, typed_session  # noqa: F401

ATTA20 = "SKU-ATTA-20"
FIRST = "Sharma ji ke yahan paanch bag das kilo atta likh do"
SCRIPT: dict[str, list[list[tuple[str, dict]]]] = {
    "पांच बैग 10 किलो के आटे के": [
        [("update_order", {"items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}]})]
    ],
    "शर्मा जी के लिए": [[("update_order", {"customer": {"query": "Sharma ji"}})]],
    FIRST: [
        [
            (
                "update_order",
                {
                    "customer": {"query": "Sharma ji"},
                    "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
                },
            )
        ]
    ],
    "nahi, chhe bag": [[("update_order", {"items": [{"qty": 6, "unit": "bag"}]})]],
    "undo": [[("undo_order", {})]],
    "nahi, 20 kilo ke bag chhe bag": [
        [
            (
                "update_order",
                {
                    "items": [
                        {"line": "L1", "sku": {"query": "20 kilo atta"}, "qty": 6, "unit": "bag"}
                    ]
                },
            )
        ]
    ],
    "Verma ji do bag das kilo atta": [
        [
            (
                "update_order",
                {
                    "customer": {"query": "Verma ji"},
                    "items": [{"sku": {"query": "10 kilo atta"}, "qty": 2, "unit": "bag"}],
                },
            )
        ]
    ],
}


@pytest.fixture
def session(typed_session):  # noqa: F811
    ws, live, project, turn = typed_session

    original = live.send_client_content

    async def scripted(*, turns: types.Content, turn_complete: bool) -> None:
        await original(turns=turns, turn_complete=turn_complete)
        live.silent = False
        live.split_stream = False
        if turns.parts[0].text in SCRIPT:
            live.calls = SCRIPT[turns.parts[0].text]

    live.send_client_content = scripted
    return ws, live, project, turn


def shown(events: list[dict]) -> str:
    return " ".join(event.get("text", "") for event in events)


def test_vc002_quantity_then_customer(session) -> None:
    ws, live, project, turn = session
    first = turn("पांच बैग 10 किलो के आटे के")
    data = live.responses["update_order"][-1]["data"]
    assert data["missing"] == ["customer"] and "speak" not in data
    assert "Confirm karun?" not in shown(first)
    second = turn("शर्मा जी के लिए")
    assert "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100. Confirm karun?" in shown(
        second
    )
    assert FirestoreConnector(project).get_order("A-1042") is None
    ws.send_json({"type": "stop"})


def test_vc001_order_correct_confirm(session) -> None:
    ws, live, project, turn = session
    assert "total Rs 2,100. Confirm karun?" in shown(turn(FIRST))
    assert "6 bag Atta 10 kg bag, total Rs 2,520. Confirm karun?" in shown(turn("nahi, chhe bag"))
    assert FirestoreConnector(project).get_order("A-1042") is None
    committed = turn("haan")
    assert {"type": "order.update", "order_id": "A-1042", "status": "confirmed"} in committed
    order = FirestoreConnector(project).get_order("A-1042")
    assert order is not None and order["total"] == 2520 and order["status"] == "confirmed"
    assert FirestoreConnector(project).get_sku(ATTA)["stock"] == 194
    ws.send_json({"type": "stop"})


def test_next_order_after_a_commit_starts_on_a_clean_slate(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    reply = turn("Verma ji do bag das kilo atta")
    data = live.responses["update_order"][-1]["data"]
    assert [line["sku_id"] for line in data["lines"]] == [ATTA] and data["total"] == 840
    assert data["customer"]["customer_id"] == "C-004"
    assert "Verma Mart: 2 bag Atta 10 kg bag, total Rs 840." in shown(reply)
    ws.send_json({"type": "stop"})


def test_vc001_amend_after_confirm_is_undo_then_re_enter(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("nahi, chhe bag")
    turn("haan")
    undone = turn("undo")
    assert {"type": "order.update", "order_id": "A-1042", "status": "undone"} in undone
    amended = turn("nahi, 20 kilo ke bag chhe bag")
    assert "6 bag Atta 20 kg bag, total Rs 4,920. Confirm karun?" in shown(amended)
    committed = turn("haan")
    assert {"type": "order.update", "order_id": "A-1043", "status": "confirmed"} in committed
    erp = FirestoreConnector(project)
    old, new = erp.get_order("A-1042"), erp.get_order("A-1043")
    assert old["status"] == "undone" and new["status"] == "confirmed" and new["total"] == 4920
    assert old["replaced_by"] == "A-1043" and new["replaces"] == "A-1042"
    assert erp.get_sku(ATTA)["stock"] == 200 and erp.get_sku(ATTA20)["stock"] == 94
    customer = erp.get_customer("C-001")
    assert customer["outstanding"] == 38520
    ws.send_json({"type": "stop"})


def test_slate_mode_exposes_the_slate_tools_and_only_the_packs_read_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pack = load_pack("distributor_orders")
    monkeypatch.delenv("ORDER_TOOL", raising=False)
    names = {d.name for d in live_config(pack, "p").tools[0].function_declarations}
    writers = {"update_order", "request_approval", "confirm_order", "undo_order"}
    assert names == writers | {"list_customers", "area_pending", "stock_check", "recent_orders"}
    monkeypatch.setenv("ORDER_TOOL", "legacy")
    names = {d.name for d in live_config(pack, "p").tools[0].function_declarations}
    assert "upsert_draft" in names and "update_order" not in names


def test_slate_prompt_lists_ids_and_drops_the_old_steps() -> None:
    from datetime import datetime

    pack = load_pack("distributor_orders")
    customers = [{"customer_id": "C-001", "name": "Sharma General Store", "aliases": ["Sharma ji"]}]
    skus = [{"sku_id": ATTA, "name": "Atta 10 kg bag", "unit": "bag", "aliases": ["atta"]}]
    prompt = build_prompt(
        pack,
        datetime(2026, 12, 1, 10),
        "Sharma General Store",
        catalog=catalog_block(customers, skus),
    )
    assert "C-001: Sharma General Store (Sharma ji)" in prompt
    assert "SKU-ATTA-10: Atta 10 kg bag [bag] (atta)" in prompt
    assert "update_order once per rep turn" in prompt
    assert "upsert_draft" not in prompt and "find_sku" not in prompt


def test_repeating_a_committed_order_is_checked_again_not_replayed(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    again = turn(FIRST)
    data = live.responses["update_order"][-1]["data"]
    assert data["version"] == 2 and data["requires_approval"] is True
    assert "speak" not in data and "Confirm karun?" not in shown(again)
    turn("haan")
    assert FirestoreConnector(project).get_order("A-1043") is None
    ws.send_json({"type": "stop"})


def test_unrelated_order_after_an_undo_does_not_inherit_the_old_lines(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    turn("undo")
    turn("Verma ji do bag das kilo atta")
    data = live.responses["update_order"][-1]["data"]
    assert data["customer"]["customer_id"] == "C-004"
    assert [(ln["sku_id"], ln["qty"]) for ln in data["lines"]] == [(ATTA, 2)]
    turn("haan")
    order = FirestoreConnector(project).get_order("A-1043")
    assert order is not None and "replaces" not in order and order["customer_id"] == "C-004"
    assert "replaced_by" not in FirestoreConnector(project).get_order("A-1042")
    ws.send_json({"type": "stop"})


def test_a_spoken_undo_after_a_commit_does_not_depend_on_the_model(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    assert FirestoreConnector(project).get_sku(ATTA)["stock"] == 195
    undone = turn("wapas karo")  # the scripted model has no reply and calls no tool
    assert {"type": "order.update", "order_id": "A-1042", "status": "undone"} in undone
    erp = FirestoreConnector(project)
    assert erp.get_order("A-1042")["status"] == "undone" and erp.get_sku(ATTA)["stock"] == 200
    ws.send_json({"type": "stop"})


def test_cancel_with_no_confirmed_order_is_left_to_the_model(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    events = turn("cancel karo")
    assert not any(event["type"] == "order.update" for event in events)
    assert FirestoreConnector(project).get_order("A-1042") is None
    ws.send_json({"type": "stop"})
