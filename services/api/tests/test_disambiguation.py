from datetime import date, timedelta

import pytest

from app.engine.disambiguation import Candidate, EntityType, ResolutionContext, resolve_entity
from app.packs import load_pack

TODAY = date(2026, 11, 28)
PAIRS = [
    (
        "customer",
        Candidate("C-001", "Sharma General Store", ("Sharma",), 4),
        Candidate("C-002", "Sharma Kirana", ("Sharma",), 7),
        "Sharma",
    ),
    (
        "sku",
        Candidate("SKU-ATTA-10", "Atta 10 kg bag", ("atta", "aata")),
        Candidate("SKU-ATTA-5", "Atta 5 kg bag", ("atta",)),
        "atta",
    ),
    (
        "delivery",
        Candidate("A-0901", "Sharma General Store", ("Sharma",)),
        Candidate("A-0902", "Sharma Kirana", ("Sharma",)),
        "Sharma",
    ),
    (
        "pending_approval",
        Candidate("AP-0007", "Gupta Provision", ("Gupta", "A-1042")),
        Candidate("AP-0008", "Gupta Provisions East", ("Gupta", "A-1043")),
        "Gupta",
    ),
]


@pytest.mark.parametrize(("entity", "first", "second", "query"), PAIRS)
def test_shared_resolver_exact_ambiguous_and_no_signal(
    entity: EntityType,
    first: Candidate,
    second: Candidate,
    query: str,
) -> None:
    pack = load_pack("delivery_cod" if entity == "delivery" else "distributor_orders")
    candidates = [second, first]
    ambiguous = resolve_entity(pack, entity, query, candidates, ResolutionContext(day=TODAY))
    assert ambiguous.decision == "ask_detail"
    assert ambiguous.margin == 0
    assert [match.candidate.id for match in ambiguous.ranked] == sorted([first.id, second.id])
    assert (
        resolve_entity(pack, entity, query, candidates[::-1], ResolutionContext(day=TODAY))
        == ambiguous
    )

    exact = resolve_entity(pack, entity, first.id.lower(), candidates, ResolutionContext())
    assert exact.decision == "proceed"
    assert [match.candidate.id for match in exact.ranked] == [first.id]
    assert exact.margin > 0
    assert "read-back" in exact.next

    for query_without_signal in ("", "Zxqv"):
        absent = resolve_entity(pack, entity, query_without_signal, candidates, ResolutionContext())
        assert absent.decision == "ask_detail"
        assert absent.ranked == [] and absent.margin == 0


def test_usual_sku_suggests_quantity_only_for_readback() -> None:
    pack = load_pack("distributor_orders")
    _, usual, other, query = PAIRS[1]
    context = ResolutionContext(
        day=TODAY,
        history={usual.id: 9, other.id: 1},
        last_mentioned=usual.id,
        usual_quantities={usual.id: 18},
    )
    choice = resolve_entity(pack, "sku", query, [other, usual], context)
    assert choice.decision == "ask_yes_no" and choice.ranked[0].candidate.id == usual.id
    assert "18" not in choice.next

    exact = resolve_entity(pack, "sku", usual.id, [other, usual], context)
    assert exact.decision == "proceed"
    assert "18" in exact.next and "confirm" in exact.next and "read-back" in exact.next
    assert exact.ranked[0].candidate == usual

    contextual = resolve_entity(pack, "sku", "", [other, usual], context)
    assert contextual.decision == "ask_yes_no"


def test_route_day_and_recent_session_evidence() -> None:
    pack = load_pack("distributor_orders")
    _, first, second, query = PAIRS[0]
    stale_route = ResolutionContext(
        route=4,
        route_day=TODAY - timedelta(days=1),
        day=TODAY,
    )
    stale = resolve_entity(pack, "customer", query, [first, second], stale_route)
    assert stale.margin == 0 and stale.decision == "ask_detail"
    current = resolve_entity(
        pack,
        "customer",
        query,
        [first, second],
        ResolutionContext(route=7, route_day=TODAY, day=TODAY),
    )
    assert current.ranked[0].candidate.id == second.id
    assert current.margin > 0 and current.decision == "ask_detail"

    recent = resolve_entity(
        pack,
        "customer",
        query,
        [first, second],
        ResolutionContext(
            day=TODAY,
            recency={first.id: TODAY - timedelta(days=2), second.id: TODAY},
            last_mentioned=second.id,
        ),
    )
    assert recent.ranked[0].candidate.id == second.id
    assert recent.decision == "ask_yes_no"


@pytest.mark.parametrize("entity", ["delivery", "pending_approval"])
def test_linked_order_reference_beats_shared_retailer_name(entity: EntityType) -> None:
    pack = load_pack("delivery_cod" if entity == "delivery" else "distributor_orders")
    first_id, second_id = ("A-1042", "A-1043") if entity == "delivery" else ("AP-0007", "AP-0008")
    first = Candidate(first_id, "Sharma General Store", ("A-1042",))
    second = Candidate(second_id, "Sharma General Store", ("A-1043",))
    result = resolve_entity(pack, entity, "A-1043", [first, second], ResolutionContext())
    assert result.decision == "proceed" and result.ranked[0].candidate == second
