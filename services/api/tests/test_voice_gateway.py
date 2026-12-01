from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai import types

from app.agent.live import live_config
from app.agent.voice import VoiceSession, is_junk, normalize_voice_numbers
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
        ("आटा", 20, True),
        ("haan", 20, False),
        ("nahi chhe bag", 20, False),
        ("6", 20, False),
    ],
)
def test_voice_junk_gate(text, snr, junk):
    assert is_junk(text, {"sharma", "bag", "kg", "atta"}, snr) is junk


def test_verified_short_product_reply_still_needs_acceptable_audio_and_language():
    assert not is_junk("आटा", {"आटा"}, 20, verified_product_reply=True)
    assert is_junk("आटा", {"आटा"}, 4, verified_product_reply=True)
    assert is_junk("atta", {"atta"}, 20, language_code="pt-BR", verified_product_reply=True)


def test_number_normalization_preserves_unit_and_product_size():
    assert normalize_voice_numbers("Sharma ji paanch bags of das kilo atta") == (
        "Sharma ji 5 bags of 10 kilo atta"
    )
    assert normalize_voice_numbers("not sixty-six") == "not sixty-six"
    assert normalize_voice_numbers("छह बैग कर दो।") == "6 बैग कर दो।"
    assert normalize_voice_numbers("do bags kar do") == "2 bags kar do"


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
    assert calls[-1] == ("edit_draft_line", "nahi 6 bag")
    await session.on_message(tool("read2", "readback"))
    await session.on_message(audio)
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed("haan"))
    await session.on_message(tool("confirm", "confirm_order", rep_confirmed=True))
    assert calls[-1] == ("confirm_order", "haan")
    engine.record_user_turn.assert_called_with("haan")
    assert any(call.args[0].get("order_id") == "A-1042" for call in ws.send_json.await_args_list)


@pytest.mark.parametrize(
    "phrase", ["twenty five", "minus five", "two point five", "2 five", "twenty 5"]
)
def test_unsupported_compound_quantities_cannot_corrobate_tail(phrase):
    assert normalize_voice_numbers(f"{phrase} bags of atta").split()[-4] == "invalidnumber"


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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order", "correction"),
    [
        ("Sharma ji paanch bags of das kilo atta", "nahi chhe bag"),
        ("शर्मा जी के लिए पाँच बैग दस किलो आटा", "नहीं, छह बैग"),
    ],
)
async def test_real_engine_edits_quantity_and_reads_back_current_total(order, correction):
    from app.agent.voice import voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    ws, live, erp = AsyncMock(), AsyncMock(), FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    session = VoiceSession(
        ws, engine, live, voice_lexicon(engine, erp.list_customers(), erp.list_skus())
    )
    session.snr = 20
    await session.on_message(transcribed(order))
    await session.on_message(
        tool(
            "upsert",
            "upsert_draft",
            customer_id="C-001",
            lines=[{"sku_id": "SKU-ATTA-10", "qty": 5}],
        )
    )
    await session.on_message(tool("validate1", "validate_draft"))
    await session.on_message(tool("read1", "readback"))
    assert session.turn.readback[2] == "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."
    await session.on_message(event(interrupted=True))
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed(correction))
    await session.on_message(tool("edit", "edit_draft_line", sku_id="SKU-ATTA-10", qty=6))
    await session.on_message(tool("validate2", "validate_draft"))
    await session.on_message(tool("read2", "readback"))
    assert session.turn.readback[2] == "Sharma General Store: 6 bag Atta 10 kg bag, total Rs 2,520."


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
@pytest.mark.parametrize(
    ("transcript", "call"),
    [
        (
            "शर्मा जी को 5 kg आटा।",
            tool(
                "draft",
                "upsert_draft",
                customer_id="C-001",
                lines=[{"sku_id": "SKU-ATTA-10", "qty": 5}],
            ),
        ),
        ("60", tool("edit", "edit_draft_line", sku_id="SKU-ATTA-10", qty=6)),
    ],
)
async def test_misheard_quantities_cannot_change_draft_or_prompt_confirmation(
    monkeypatch, transcript, call
):
    session, ws, live, _ = setup_voice()
    dispatch = Mock(return_value={"ok": True, "code": "OK", "data": {}})
    monkeypatch.setattr("app.agent.voice.dispatch", dispatch)
    await session.on_message(transcribed(transcript))
    await session.on_message(call)
    await session.on_message(
        event(
            output_transcription=types.Transcription(text="Six bags, confirm?"),
            model_turn=types.Content(
                parts=[types.Part(inline_data=types.Blob(data=bytes(2), mime_type="audio/pcm"))]
            ),
            turn_complete=True,
        )
    )
    dispatch.assert_not_called()
    ws.send_bytes.assert_not_awaited()
    result = live.send_tool_response.await_args.kwargs["function_responses"][0].response
    assert result["code"] == "INVALID_STATE"
    captions = [item.args[0].get("text") for item in ws.send_json.await_args_list]
    assert any("kitne" in (text or "").lower() for text in captions)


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
@pytest.mark.parametrize(
    ("reply", "accept"),
    [
        ("6 बैग कर दो।", True),
        ("5 किलो के 6 बैग।", True),
        ("5 किलो के छह बैग कर दो।", True),
        ("10 किलो के छह बैग कर दो।", False),
    ],
)
async def test_quantity_reply_completes_only_the_previous_explicit_sku(reply, accept):
    from app.agent.voice import voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    ws, live, erp = AsyncMock(), AsyncMock(), FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    customers, skus = erp.list_customers(), erp.list_skus()
    session = VoiceSession(ws, engine, live, voice_lexicon(engine, customers, skus), skus=skus)
    session.snr = 20
    sku_id = "SKU-ATTA-5"

    await session.on_message(transcribed("Sharma ji ka 5 kilo atta."))
    await session.on_message(
        tool(
            "unverified-quantity",
            "upsert_draft",
            customer_id="C-001",
            lines=[{"sku_id": sku_id, "qty": 5}],
        )
    )
    assert engine.draft is None
    await session.on_message(event(turn_complete=True))
    await session.on_message(transcribed(reply))
    await session.on_message(
        tool(
            "spoken-quantity",
            "upsert_draft",
            customer_id="C-001",
            lines=[{"sku_id": sku_id, "qty": 6}],
        )
    )
    if accept:
        await session.on_message(tool("validate", "validate_draft"))
        await session.on_message(tool("read", "readback"))
        assert (
            session.turn.readback[2] == "Sharma General Store: 6 bag Atta 5 kg bag, total Rs 1,320."
        )
    else:
        assert engine.draft is None


@pytest.mark.asyncio
async def test_bare_bag_count_does_not_choose_between_two_product_sizes():
    from app.agent.voice import voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    ws, live, erp = AsyncMock(), AsyncMock(), FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    customers, skus = erp.list_customers(), erp.list_skus()
    session = VoiceSession(ws, engine, live, voice_lexicon(engine, customers, skus), skus=skus)
    session.snr = 20
    await session.on_message(transcribed("Sharma ji ka atta."))
    await session.on_message(event(generation_complete=True, turn_complete=True))
    await session.on_message(transcribed("6 बैग कर दो।"))
    await session.on_message(
        tool(
            "guess", "upsert_draft", customer_id="C-001", lines=[{"sku_id": "SKU-ATTA-5", "qty": 6}]
        )
    )
    assert engine.draft is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "count_reply", "product", "customer_id", "sku_id", "qty", "expected"),
    [
        (
            "Sharma ji ka 5 bag 10 kilo ka.",
            "5 बैग",
            "10 किलो आटा।",
            "C-001",
            "SKU-ATTA-10",
            5,
            "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100.",
        ),
        (
            "शर्मा जी के नाम पर 5 किलो के 10 बैग।",
            "10 बैग",
            "आटा",
            "C-001",
            "SKU-ATTA-5",
            10,
            "Sharma General Store: 10 bag Atta 5 kg bag, total Rs 2,200.",
        ),
        (
            "Gupta ji ka 3 cases.",
            "3 peti",
            "Parle-G",
            "C-003",
            "SKU-PARLEG-12",
            3,
            "Gupta Provision: 3 case Parle-G biscuits (12 packs), total Rs 720.",
        ),
    ],
)
async def test_missing_product_asks_for_product_and_preserves_explicit_count(
    first, count_reply, product, customer_id, sku_id, qty, expected
):
    from app.agent.voice import voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    ws, live, erp = AsyncMock(), AsyncMock(), FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    customers, skus = erp.list_customers(), erp.list_skus()
    session = VoiceSession(ws, engine, live, voice_lexicon(engine, customers, skus), skus=skus)
    session.snr = 20

    for text in (first, "हां।", count_reply):
        await session.on_message(transcribed(text))
        await session.on_message(tool("guess-sku", "find_sku", query="10 kilo atta"))
        response = live.send_tool_response.await_args.kwargs["function_responses"][0].response
        assert response["code"] == "INVALID_STATE"
        assert "product" in response["data"]["next"].lower()
        await session.on_message(
            tool(
                "unverified-draft",
                "upsert_draft",
                customer_id=customer_id,
                lines=[{"sku_id": sku_id, "qty": qty}],
            )
        )
        assert engine.draft is None
        await session.on_message(event(turn_complete=True))

    await session.on_message(transcribed(product))
    await session.on_message(tool("verify-sku", "find_sku", query=product))
    sku_reply = live.send_tool_response.await_args.kwargs["function_responses"][0].response
    assert sku_reply["ok"] and not sku_reply["data"]["needs_disambiguation"]
    assert sku_reply["data"]["matches"][0]["sku_id"] == sku_id
    await session.on_message(
        tool(
            "verified-draft",
            "upsert_draft",
            customer_id=customer_id,
            lines=[{"sku_id": sku_id, "qty": qty}],
        )
    )
    await session.on_message(tool("validate", "validate_draft"))
    await session.on_message(tool("read", "readback"))
    assert session.turn.readback[2] == expected


@pytest.mark.parametrize(
    "text", ["Don't send 5 bags", "5 bags nahi", "5 bags?", "5 bags and 6 cases"]
)
def test_unbound_count_must_be_single_and_unambiguous(text):
    from app.agent.evidence import pending_product
    from tests.test_engine_core import FixtureErp

    assert pending_product(text, load_pack("distributor_orders"), FixtureErp().list_skus()) is None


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
