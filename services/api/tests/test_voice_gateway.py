from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai import types

from app.agent.live import live_config
from app.agent.voice import VoiceSession, is_junk
from app.packs import load_pack


@pytest.mark.parametrize(
    ("text", "snr", "junk"),
    [
        ("¿Qué hora es?", 20, True),
        ("Germany ke aage bhejna hai", 20, True),
        ("Certo. Então, pode vender 10 kg de hortelã.", 20, True),
        ("six bags", 20, False),
        ("Sharma ji 5 bag atta", 4.9, True),
        ("a", 20, True),
        ("आटा", 20, False),
        ("haan", 20, False),
        ("nahi chhe bag", 20, False),
        ("6", 20, False),
        ("अच्छा ठीक है।", 20, False),
        ("thanks for watching", 20, True),
        ("कैंसिल कर दो", 20, False),
    ],
)
def test_voice_junk_gate(text, snr, junk):
    assert is_junk(text, {"sharma", "bag", "kg", "atta"}, snr) is junk


def test_voice_enables_input_transcription():
    pack = load_pack("distributor_orders")
    config = live_config(pack, "prompt", voice=True)
    assert config.input_audio_transcription.custom_vocabulary is None
    assert config.input_audio_transcription.mode == types.AudioTranscriptionConfigMode.VERBATIM
    assert config.input_audio_transcription.language_codes == ["hi-IN", "en-IN", "ta-IN"]
    detector = config.realtime_input_config.automatic_activity_detection
    assert detector.silence_duration_ms == 700
    assert live_config(pack, "prompt").input_audio_transcription is None


def event(**kwargs):
    return types.LiveServerMessage(server_content=types.LiveServerContent(**kwargs))


def tool(call_id, name, **kwargs):
    return types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[types.FunctionCall(id=call_id, name=name, args=kwargs)]
        )
    )


def transcribed(text, *, finished=True):
    return event(input_transcription=types.Transcription(text=text, finished=finished))


def setup_voice():
    ws, live, engine = AsyncMock(), AsyncMock(), Mock()
    engine.pack = load_pack("distributor_orders")
    engine.erp.list_skus.return_value = []
    engine.check_claim.return_value = None
    engine.draft.id, engine.draft.version = "draft", 1
    engine.draft.lines = []
    return VoiceSession(ws, engine, live, {"sharma", "atta", "bag"}), ws, live, engine


@pytest.mark.asyncio
async def test_junk_waits_for_final_and_blocks_every_tool():
    session, ws, live, engine = setup_voice()
    await session.on_message(transcribed("¿Qué ", finished=False))
    await session.on_message(tool("one", "upsert_draft", customer_id="C-001"))
    live.send_tool_response.assert_not_awaited()
    await session.on_message(transcribed("hora es?"))
    await session.on_message(tool("two", "edit_draft_line", qty=6))
    engine.upsert_draft.assert_not_called()
    engine.edit_draft_line.assert_not_called()
    assert engine.emit_trace.call_args.args[3:5] == ("junk_transcript", "warn")
    for call in live.send_tool_response.await_args_list:
        result = call.kwargs["function_responses"][0].response
        assert result["code"] == "INVALID_STATE"
        assert (
            result["data"]["next"] == "Say 'Awaaz clear nahi aayi, dobara bolna?' and nothing else"
        )
    assert any(
        call.args[0].get("text") == "Awaaz clear nahi aayi, dobara bolna?"
        for call in ws.send_json.await_args_list
    )


@pytest.mark.asyncio
async def test_interruption_flushes_and_requires_a_new_completed_readback(monkeypatch):
    session, ws, live, engine = setup_voice()
    engine.draft.lines = [SimpleNamespace(sku_id="SKU-ATTA-10", unit="bag")]
    calls = []

    def dispatch(engine, call, evidence):
        calls.append((call.name, evidence.transcript))
        if call.name == "readback":
            return {
                "ok": True,
                "code": "OK",
                "data": {
                    "draft_id": "draft",
                    "version": engine.draft.version,
                    "speak": "Read-back.",
                },
            }
        if call.name == "edit_draft_line":
            engine.draft.version += 1
        return {"ok": True, "code": "OK", "data": {"order_id": "A-1042", "status": "confirmed"}}

    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    audio = event(
        model_turn=types.Content(
            parts=[
                types.Part(inline_data=types.Blob(data=b"\0\0", mime_type="audio/pcm;rate=24000"))
            ]
        ),
        output_transcription=types.Transcription(text="Read-back."),
    )
    await session.on_message(transcribed("Sharma ji 5 bag atta"))
    await session.on_message(tool("read1", "readback"))
    await session.on_message(audio)
    ws.send_bytes.assert_awaited_once_with(b"\0\0")
    ws.send_json.reset_mock()
    await session.on_message(event(interrupted=True))
    assert ws.send_json.await_args_list[0].args[0] == {"type": "audio.flush"}
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("haan"))
    await session.on_message(tool("early", "confirm_order", rep_confirmed=True))
    assert not any(name == "confirm_order" for name, _ in calls)
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("nahi chhe bag"))
    await session.on_message(tool("edit", "edit_draft_line", sku_id="SKU-ATTA-10", qty=6))
    assert calls[-1] == ("edit_draft_line", "nahi chhe bag")
    await session.on_message(tool("read2", "readback"))
    await session.on_message(audio)
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("haan"))
    await session.on_message(tool("confirm", "confirm_order", rep_confirmed=True))
    assert calls[-1] == ("confirm_order", "haan")
    engine.record_user_turn.assert_called_with("haan", heard="haan")
    assert any(call.args[0].get("order_id") == "A-1042" for call in ws.send_json.await_args_list)


@pytest.mark.asyncio
async def test_voice_pump_accepts_only_pcm_frames_in_the_contract_range():
    session, ws, live, _ = setup_voice()
    pcm = bytes(640)
    ws.receive.side_effect = [
        {"type": "websocket.receive", "bytes": bytes(32)},
        {"type": "websocket.receive", "bytes": pcm},
        {"type": "websocket.receive", "text": '{"type":"noise","level_db":-40,"snr_db":22}'},
        {"type": "websocket.receive", "text": '{"type":"stop"}'},
    ]
    await session._receive_client()
    live.send_realtime_input.assert_awaited_once_with(
        audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
    )
    assert session.snr == 22


def real_voice_session():
    from app.agent.voice import voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    erp = FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    session = VoiceSession(
        AsyncMock(),
        engine,
        AsyncMock(),
        voice_lexicon(engine, erp.list_customers(), erp.list_skus()),
    )
    session.snr = 20
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order", "correction"),
    [
        ("Sharma ji paanch bags of das kilo atta", "nahi chhe bag"),
        ("शर्मा जी के लिए पाँच बैग दस किलो आटा", "नहीं, छह बैग"),
    ],
)
async def test_real_engine_edits_quantity_and_reads_back_current_total(order, correction):
    session = real_voice_session()
    customer = "Sharma ji" if order.startswith("Sharma") else "शर्मा जी"
    await session.on_message(transcribed(order))
    await session.on_message(
        tool(
            "u1",
            "update_order",
            customer={"query": customer},
            items=[{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        )
    )
    assert session.turn.readback[2] == "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."
    await session.on_message(event(interrupted=True))
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed(correction))
    await session.on_message(tool("u2", "update_order", items=[{"qty": 6}]))
    assert session.turn.readback[2] == "Sharma General Store: 6 bag Atta 10 kg bag, total Rs 2,520."


@pytest.mark.asyncio
async def test_vc002_voice_quantity_then_customer_keeps_the_draft():
    session = real_voice_session()
    await session.on_message(transcribed("पांच बैग 10 किलो के आटे के"))
    await session.on_message(
        tool(
            "u1",
            "update_order",
            items=[{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        )
    )
    first = session.live.send_tool_response.await_args.kwargs["function_responses"][0].response
    assert first["data"]["missing"] == ["customer"] and session.turn.readback is None
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("शर्मा जी के लिए"))
    await session.on_message(tool("u2", "update_order", customer={"query": "Sharma ji"}))
    assert session.turn.readback[2] == "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."


@pytest.mark.asyncio
async def test_voice_quantity_not_in_the_transcript_is_not_applied():
    session = real_voice_session()
    await session.on_message(transcribed("Sharma ji ke liye das kilo atta"))
    await session.on_message(
        tool(
            "u1",
            "update_order",
            customer={"query": "Sharma ji"},
            items=[{"sku": {"query": "10 kilo atta"}, "qty": 10, "unit": "bag"}],
        )
    )
    result = session.live.send_tool_response.await_args.kwargs["function_responses"][0].response
    assert result["data"]["lines"][0]["status"] == "unbound_qty"
    assert session.turn.readback is None


@pytest.mark.asyncio
async def test_cancelled_untranscribed_tool_cannot_run():
    session, ws, live, engine = setup_voice()
    await session.on_message(tool("cancel-me", "upsert_draft", customer_id="C-001"))
    await session.on_message(
        types.LiveServerMessage(
            tool_call_cancellation=types.LiveServerToolCallCancellation(ids=["cancel-me"])
        )
    )
    await session.on_message(transcribed("Sharma ji 5 bag atta"))
    live.send_tool_response.assert_not_awaited()
    engine.upsert_draft.assert_not_called()
    ws.send_bytes.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_spoken_total_does_not_arm_confirmation(monkeypatch):
    session, ws, _, engine = setup_voice()

    def dispatch(engine, call, evidence):
        assert call.name == "readback"
        return {
            "ok": True,
            "code": "OK",
            "data": {"draft_id": "draft", "version": 1, "speak": "Total Rs 2,520."},
        }

    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(tool("read", "readback"))
    await session.on_message(
        event(
            model_turn=types.Content(
                parts=[types.Part(inline_data=types.Blob(data=bytes(2), mime_type="audio/pcm"))]
            ),
            output_transcription=types.Transcription(text="Total Rs 2,100."),
            turn_complete=True,
        )
    )
    assert any(
        call.args[0].get("code") == "READBACK_REQUIRED" for call in ws.send_json.await_args_list
    )
    await session.on_message(transcribed("haan"))
    await session.on_message(tool("confirm", "confirm_order", rep_confirmed=True))
    engine.confirm_order.assert_not_called()


@pytest.mark.asyncio
async def test_unmarked_native_transcript_waits_for_end_of_speech_and_tool(monkeypatch):
    session, ws, live, engine = setup_voice()
    dispatch = Mock(return_value={"ok": True, "code": "OK", "data": {}})
    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)

    await session.on_message(transcribed("Sharma ji ", finished=None))
    await session.on_message(tool("lookup", "find_customer", query="Sharma ji"))
    dispatch.assert_not_called()
    await session.on_message(transcribed("5 bag 10 kilo atta", finished=None))
    dispatch.assert_not_called()
    await session._on_speech_end(100)
    assert dispatch.call_args.args[2].transcript == "Sharma ji 5 bag 10 kilo atta"
    assert ws.send_json.await_args_list[-2].args[0]["final"] is True
    live.send_tool_response.assert_awaited_once()


@pytest.mark.asyncio
async def test_explicit_interim_cannot_authorize_a_voice_tool(monkeypatch):
    session, _, live, _ = setup_voice()
    dispatch = Mock()
    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    await session.on_message(transcribed("haan", finished=False))
    await session._on_speech_end(100)
    await session.on_message(tool("yes", "confirm_order", rep_confirmed=True))
    dispatch.assert_not_called()
    live.send_tool_response.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("after_tool", [False, True])
async def test_empty_completion_frame_preserves_unmarked_transcript_for_tool_follow_up(
    monkeypatch, after_tool
):
    session, _, live, _ = setup_voice()
    dispatch = Mock(return_value={"ok": True, "code": "OK", "data": {}})
    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    await session.on_message(transcribed("Sharma ji 5 bag 10 kilo atta", finished=None))
    await session._on_speech_end(100)
    if after_tool:
        await session.on_message(tool("first-lookup", "find_sku", query="10 kilo atta"))
        await session.on_message(event(generation_complete=True))
    await session.on_message(event(turn_complete=True))
    await session.on_message(tool("lookup-after-boundary", "find_customer", query="Sharma ji"))
    assert dispatch.call_args.args[2].transcript == "Sharma ji 5 bag 10 kilo atta"
    assert live.send_tool_response.await_count == 1 + after_tool


@pytest.mark.asyncio
async def test_unmarked_turn_can_play_a_clarification_without_tool_calls():
    session, ws, _, _ = setup_voice()
    await session.on_message(transcribed("Sharma ji", finished=None))
    await session._on_speech_end(100)
    await session.on_message(
        event(
            output_transcription=types.Transcription(text="Which product?"),
            model_turn=types.Content(
                parts=[types.Part(inline_data=types.Blob(data=bytes(2), mime_type="audio/pcm"))]
            ),
        )
    )
    ws.send_bytes.assert_awaited_once_with(bytes(2))


@pytest.mark.asyncio
async def test_reported_unsupported_language_cannot_reach_order_tools():
    session, _, live, engine = setup_voice()
    await session.on_message(
        event(
            input_transcription=types.Transcription(
                text="Order 5 bag atta",
                finished=True,
                language_code="pt-BR",
            )
        )
    )
    await session.on_message(tool("lookup", "find_sku", query="atta"))
    engine.find_sku.assert_not_called()
    assert live.send_tool_response.await_args.kwargs["function_responses"][0].response["code"] == (
        "INVALID_STATE"
    )


@pytest.mark.asyncio
async def test_unmarked_junk_without_detected_speech_does_not_play_reask():
    session, ws, _, engine = setup_voice()
    await session.on_message(transcribed("Ciao.", finished=None))
    await session.on_message(event(generation_complete=True))
    await session.on_message(event(turn_complete=True))
    engine.record_user_turn.assert_not_called()
    assert not any(
        item.args[0]["type"] == "transcript.agent" for item in ws.send_json.await_args_list
    )


@pytest.mark.asyncio
async def test_client_undo_frame_is_scoped_to_the_session():
    session, ws, live, engine = setup_voice()
    engine.undo_order.return_value = SimpleNamespace(ok=False, code="NOT_FOUND", message="No.")
    ws.receive.side_effect = [
        {"type": "websocket.receive", "text": '{"type":"undo","order_id":"A-1001"}'},
        {"type": "websocket.receive", "text": '{"type":"stop"}'},
    ]
    await session._receive_client()
    engine.undo_order.assert_called_once_with({"order_id": "A-1001"}, own_session_only=True)
    assert any(call.args[0].get("code") == "NOT_FOUND" for call in ws.send_json.await_args_list)


@pytest.mark.asyncio
async def test_a_batch_of_lookups_runs_concurrently_and_answers_in_order(monkeypatch):
    import time

    session, ws, live, engine = setup_voice()

    def dispatch(engine, call, evidence):
        time.sleep(0.3)
        return {"ok": True, "code": "OK", "data": {"name": call.name}}

    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    await session.on_message(transcribed("Sharma ji 5 bag atta"))
    batch = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[
                types.FunctionCall(id="c", name="find_customer", args={"query": "Sharma ji"}),
                types.FunctionCall(id="s", name="find_sku", args={"query": "atta"}),
            ]
        )
    )
    started = time.monotonic()
    await session.on_message(batch)
    assert time.monotonic() - started < 0.5
    responses = live.send_tool_response.await_args.kwargs["function_responses"]
    assert [response.id for response in responses] == ["c", "s"]
    assert session.turn.tool_ms < 500


def traced(engine, name):
    return [call.args for call in engine.emit_trace.call_args_list if call.args[3] == name]


@pytest.mark.asyncio
async def test_turn_timeline_events_record_transcript_final_and_model_first_token(monkeypatch):
    session, ws, live, engine = setup_voice()
    monkeypatch.setattr(
        "app.agent.voice.dispatch",
        lambda engine, call, evidence: {"ok": True, "code": "OK", "data": {}},
    )
    ticks = iter(float(100 + step * 0.5) for step in range(1000))
    monkeypatch.setattr("app.agent.voice.monotonic", lambda: next(ticks))
    await session._on_speech_end(1_000)
    await session.on_message(transcribed("Sharma ji 5 bag atta"))
    await session.on_message(tool("lookup", "find_customer", query="Sharma ji"))
    [final] = traced(engine, "transcript_final")
    assert final[1:3] == ("heard", "system") and final[4] == "ok"
    assert isinstance(final[5], int) and final[5] >= 0
    [first] = traced(engine, "model_first_token")
    assert first[1:3] == ("speak", "agent")
    assert first[6]["first"] == "tool_call"
    assert first[5] >= final[5]


@pytest.mark.asyncio
async def test_audible_start_is_measured_on_the_client_clock_only():
    session, ws, live, engine = setup_voice()
    ws.receive.side_effect = [
        {
            "type": "websocket.receive",
            "text": '{"type":"audio.started","client_ts":5000,"last_voiced_ts":3800,'
            '"output_latency_ms":24}',
        },
        {"type": "websocket.receive", "text": '{"type":"audio.started","client_ts":"x"}'},
        {
            "type": "websocket.receive",
            "text": '{"type":"audio.started","client_ts":5000,"last_voiced_ts":6000}',
        },
        {"type": "websocket.receive", "text": '{"type":"stop"}'},
    ]
    await session._receive_client()
    [event] = traced(engine, "audible_start")
    assert event[1:5] == ("speak", "system", "audible_start", "ok")
    assert event[5] == 1200
    assert event[6] == {"output_latency_ms": 24}


def approval_voice_session():
    from app.agent.approval_bridge import ApprovalBridge
    from app.engine.drafts import Draft

    session = real_voice_session()
    bridge = Mock(spec=ApprovalBridge)
    session.bridge = bridge
    session.engine.draft = Draft(
        id="draft",
        version=2,
        customer_id="C-001",
        lines=[],
        customer_evidence=None,
        sku_evidence={},
        qty_evidence={},
        approval_id="AP-0007",
    )
    return session, bridge


@pytest.mark.asyncio
async def test_approved_event_says_the_order_is_booked_in_an_injected_turn():
    """A phone test: the owner approved on WhatsApp, the engine booked the order, and the voice
    session said nothing; asked, the agent answered that no approval had come."""
    session, _ = approval_voice_session()
    await session._approval_event(
        {
            "approval_id": "AP-0007",
            "status": "approved",
            "order_id": "A-1042",
            "order_status": "confirmed",
            "total": 12900,
            "customer": "Sharma General Store",
        }
    )
    sent = session.live.send_client_content.await_args.kwargs
    text = sent["turns"].parts[0].text
    assert text.startswith("SYSTEM EVENT: approval AP-0007 is approved.")
    assert (
        "Approval aa gaya. Order A-1042 confirmed, Sharma General Store, total Rs 12,900." in text
    )
    assert sent["turn_complete"] is True
    assert session.turn.readback is None and not session.turn.confirmed
    assert session.engine.claims.status == "placed"
    updates = [c.args[0] for c in session.ws.send_json.await_args_list]
    assert {"type": "order.update", "order_id": "A-1042", "status": "confirmed"} in updates


@pytest.mark.asyncio
async def test_approved_but_not_booked_event_does_not_claim_a_booking():
    session, _ = approval_voice_session()
    await session._approval_event(
        {
            "approval_id": "AP-0007",
            "status": "approved",
            "order_id": "A-1042",
            "order_status": "pending_approval",
            "customer": "Sharma General Store",
        }
    )
    text = session.live.send_client_content.await_args.kwargs["turns"].parts[0].text
    assert "abhi book nahi hua" in text
    assert session.engine.claims.status != "placed"


@pytest.mark.asyncio
async def test_rejected_event_tells_the_rep_the_order_did_not_happen():
    session, _ = approval_voice_session()
    await session._approval_event(
        {
            "approval_id": "AP-0007",
            "status": "rejected",
            "order_id": "A-1042",
            "order_status": "rejected",
            "customer": "Sharma General Store",
        }
    )
    text = session.live.send_client_content.await_args.kwargs["turns"].parts[0].text
    assert "reject kar diya" in text and "Order nahi hua" in text
    assert session.turn.readback is None


@pytest.mark.asyncio
async def test_a_successful_request_starts_the_expiry_timer():
    session, bridge = approval_voice_session()
    call = types.FunctionCall(id="1", name="request_approval", args={})
    await session._after(
        call, {"ok": True, "code": "OK", "data": {"approval_id": "AP-0007", "status": "pending"}}
    )
    bridge.watch.assert_called_once_with("AP-0007")


@pytest.mark.asyncio
async def test_a_blocked_confirm_arms_a_fresh_readback_so_the_next_yes_counts(monkeypatch):
    """A phone test looped: a yes that was not a recognised yes blocked confirm_order, the model
    repeated the old read-back without calling readback, and no later yes could ever count."""
    session, ws, live, engine = setup_voice()
    calls = []

    def dispatch(engine, call, evidence):
        calls.append(call.name)
        if call.name == "readback":
            return {
                "ok": True,
                "code": "OK",
                "data": {"draft_id": "draft", "version": 1, "speak": "Read-back."},
            }
        return {"ok": True, "code": "OK", "data": {"order_id": "A-1042", "status": "confirmed"}}

    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    audio = event(
        model_turn=types.Content(
            parts=[
                types.Part(inline_data=types.Blob(data=b"\0\0", mime_type="audio/pcm;rate=24000"))
            ]
        ),
        output_transcription=types.Transcription(text="Read-back."),
    )
    await session.on_message(transcribed("theek hai"))
    await session.on_message(tool("early", "confirm_order", rep_confirmed=True))
    assert "confirm_order" not in calls and calls == ["readback"]
    await session.on_message(audio)
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("haan"))
    await session.on_message(tool("confirm", "confirm_order", rep_confirmed=True))
    assert calls[-1] == "confirm_order"
