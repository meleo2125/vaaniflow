from app.engine.drafts import OrderEngine
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp


def test_engine_tools_survive_a_failing_trace_sink() -> None:
    def broken(*args: object) -> str:
        raise RuntimeError("firestore unavailable")

    engine = OrderEngine(
        FixtureErp(),
        load_pack("distributor_orders"),
        session_id="test",
        draft_id="DR-0001",
        route=4,
        clock=lambda: NOW,
        emit_trace=broken,
    )
    result = engine.find_customer("Sharma ji")
    assert result.ok and result.data.matches[0].customer_id == "C-001"
