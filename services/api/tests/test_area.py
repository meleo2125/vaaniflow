"""D-92: retailers have an address and an area. The rep can name the area to pick between
same-named retailers, and ask who in an area is still pending (no order from the rep today)."""

import copy
from datetime import timedelta

import pytest
from google.genai import types

from app.agent.tools import READ_ONLY_TOOLS, dispatch
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.mcp.registry import REQUIRED_ACCESS
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp, discard_trace

SV_ROAD = {"C-001", "C-003", "C-004"}


def make() -> tuple[OrderEngine, FixtureErp]:
    erp = FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="area",
        draft_id="DR-AREA",
        route=4,
        clock=lambda: NOW,
        emit_trace=discard_trace,
    )
    return engine, erp


def place(erp: FixtureErp, order_id: str, customer_id: str, *, status: str, age: timedelta) -> None:
    erp.documents["orders"][order_id] = {
        "customer_id": customer_id,
        "rep_id": "R-01",
        "status": status,
        "lines": [],
        "total": 100,
        "session_id": "live-session",
        "created_at": NOW - age,
    }


def test_every_retailer_has_an_address_and_three_are_on_sv_road() -> None:
    _, erp = make()
    rows = erp.list_customers()
    assert all(row["address"] and row["area"] for row in rows)
    assert {row["customer_id"] for row in rows if row["area"] == "SV Road"} == SV_ROAD
    assert all("SV Road" in row["address"] for row in rows if row["area"] == "SV Road")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("SV Road wale Sharma ji", "C-001"),
        ("S V Road wale Sharma ji", "C-001"),
        ("sv road ke Sharma", "C-001"),
        ("एसवी रोड वाले शर्मा जी", "C-001"),
        ("Station Road wale Sharma", "C-002"),
        ("Sharma ji SV Road", "C-001"),
    ],
)
def test_the_area_picks_between_retailers_with_the_same_surname(query: str, expected: str) -> None:
    engine, _ = make()
    result = engine.find_customer(query)
    assert result.ok and result.code == "OK", result
    assert result.data.matches[0].customer_id == expected
    assert not result.data.needs_disambiguation


def test_without_an_area_sharma_is_still_ambiguous() -> None:
    engine, _ = make()
    result = engine.find_customer("Sharma")
    assert result.code == "AMBIGUOUS"


def test_a_name_that_is_not_in_the_named_area_is_not_found() -> None:
    engine, _ = make()
    result = engine.find_customer("SV Road wale Khan")
    assert not result.ok and result.code == "NOT_FOUND"


def test_recent_orders_understands_the_area_too() -> None:
    engine, _ = make()
    result = engine.recent_orders("SV Road wale Sharma ji")
    assert result.ok and result.code == "OK" and result.data.customer_id == "C-001"


def test_pending_in_an_area_lists_everyone_when_nothing_is_ordered_yet() -> None:
    engine, _ = make()
    result = engine.area_pending({"area": "SV Road"})
    assert result.ok and result.code == "OK"
    assert result.data.area == "SV Road"
    assert {row.customer_id for row in result.data.pending} == SV_ROAD
    assert result.data.handled_today == [] and result.data.total_pending == 3
    row = next(row for row in result.data.pending if row.customer_id == "C-003")
    assert row.name == "Gupta Provision" and "SV Road" in row.address and row.status == "active"


def test_a_retailer_the_rep_just_handled_leaves_the_pending_list() -> None:
    engine, erp = make()
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(hours=1))
    result = engine.area_pending({"area": "SV Road"})
    assert {row.customer_id for row in result.data.pending} == {"C-003", "C-004"}
    assert result.data.handled_today == ["Sharma General Store"]
    assert result.data.total_pending == 2


def test_an_order_waiting_for_the_owner_counts_as_handled() -> None:
    engine, erp = make()
    place(erp, "A-2001", "C-001", status="pending_approval", age=timedelta(minutes=5))
    result = engine.area_pending({"area": "SV Road"})
    assert "C-001" not in {row.customer_id for row in result.data.pending}


@pytest.mark.parametrize("status", ["rejected", "undone"])
def test_a_rejected_or_undone_order_does_not_count_as_handled(status: str) -> None:
    engine, erp = make()
    place(erp, "A-2001", "C-001", status=status, age=timedelta(hours=1))
    result = engine.area_pending({"area": "SV Road"})
    assert {row.customer_id for row in result.data.pending} == SV_ROAD


def test_today_starts_at_midnight_india_time() -> None:
    engine, erp = make()  # NOW is 17:30 on 28 Nov in India
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(hours=17))  # 00:30 today
    place(erp, "A-2002", "C-003", status="confirmed", age=timedelta(hours=18))  # 23:30 yesterday
    result = engine.area_pending({"area": "SV Road"})
    assert {row.customer_id for row in result.data.pending} == {"C-003", "C-004"}


def test_the_seeded_history_is_not_a_visit_today() -> None:
    engine, erp = make()
    seeded = [o for o in erp.documents["orders"].values() if o["session_id"] == "seed-history"]
    assert any(o["created_at"] == NOW for o in seeded)  # the delivery fixtures are stamped now
    result = engine.area_pending({"area": "SV Road"})
    assert result.data.handled_today == []


@pytest.mark.parametrize("spoken", ["SV Road", "sv road", "S V Road", "SV Road area", "एसवी रोड"])
def test_the_area_is_matched_the_way_it_is_spoken(spoken: str) -> None:
    engine, _ = make()
    result = engine.area_pending({"area": spoken})
    assert result.ok and result.data.area == "SV Road", result


def test_an_unknown_area_names_the_known_ones() -> None:
    engine, _ = make()
    result = engine.area_pending({"area": "Moon Colony"})
    assert not result.ok and result.code == "NOT_FOUND"
    assert "SV Road" in (result.data.next or "")


def test_the_pending_list_is_short_and_has_no_money() -> None:
    engine, erp = make()
    for number in range(30):
        erp.documents["customers"][f"C-9{number:02d}"] = {
            **erp.documents["customers"]["C-004"],
            "name": f"Extra {number}",
            "aliases": [f"Extra {number}"],
        }
    result = engine.area_pending({"area": "SV Road"})
    assert len(result.data.pending) <= 10 and result.data.total_pending == 33
    dumped = result.model_dump_json()
    for forbidden in ("outstanding", "credit_limit", "overdue"):
        assert forbidden not in dumped


def test_a_bad_request_is_refused_and_nothing_changes() -> None:
    engine, erp = make()
    before = copy.deepcopy(erp.documents)
    for bad in ({}, {"area": ""}, {"area": 5}, {"area": "SV Road", "limit": 3}):
        assert not engine.area_pending(bad).ok
    assert erp.documents == before
    assert engine.draft is None


def test_dispatch_and_access_know_the_new_tool() -> None:
    engine, _ = make()
    evidence = SpeechEvidence(transcript="SV Road mein kaun baaki hai", turn_id="t1", typed=True)
    call = dispatch(
        engine, types.FunctionCall(name="area_pending", args={"area": "SV Road"}), evidence
    )
    assert call["ok"] is True and call["data"]["total_pending"] == 3
    stray = types.FunctionCall(name="area_pending", args={"area": "SV Road", "x": 1})
    assert dispatch(engine, stray, evidence)["ok"] is False
    assert "area_pending" in READ_ONLY_TOOLS
    assert REQUIRED_ACCESS["area_pending"] == "read"
    assert "area_pending" in load_pack("distributor_orders").read_tools


@pytest.mark.parametrize(
    ("spoken", "customer"),
    [
        ("SV Road wale Sharma ji 5 bag das kilo atta", "Sharma General Store"),
        ("Station Road wale Sharma 5 bag das kilo atta", "Sharma Kirana"),
    ],
)
def test_an_order_names_the_retailer_by_area(spoken: str, customer: str) -> None:
    engine, _ = make()
    query = spoken.split(" 5 bag")[0]
    engine.record_user_turn("")
    result = engine.update_order(
        {
            "customer": {"query": query},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        },
        evidence=SpeechEvidence(transcript=spoken, turn_id="t1", typed=True),
    )
    assert result.ok, result
    assert result.data.customer is not None and result.data.customer.name == customer
    assert not result.data.ambiguous
