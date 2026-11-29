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
        ("Sharma ji 5 bag atta", 4.9, True),
        ("a", 20, True),
        ("haan", 20, False),
        ("nahi chhe bag", 20, False),
        ("6", 20, False),
    ],
)
def test_voice_junk_gate(text, snr, junk):
    assert is_junk(text, {"sharma", "bag", "atta"}, snr) is junk


def test_number_normalization_preserves_unit_and_product_size():
    assert normalize_voice_numbers("Sharma ji paanch bags of das kilo atta") == (
        "Sharma ji 5 bags of 10 kilo atta"
    )
    assert normalize_voice_numbers("not sixty-six") == "not sixty-six"


def test_voice_enables_input_transcription():
    pack = load_pack("distributor_orders")
    assert live_config(pack, "prompt", voice=True).input_audio_transcription is not None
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
    await session.on_message(tool("edit", "edit_draft_line", qty=6))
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
async def test_real_engine_edits_quantity_and_reads_back_current_total():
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
    await session.on_message(transcribed("Sharma ji paanch bags of das kilo atta"))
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
    await session.on_message(transcribed("nahi chhe bag"))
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
