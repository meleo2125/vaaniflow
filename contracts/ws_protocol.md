# WebSocket protocol: `/ws/rep`

Connect: `wss://<host>/ws/rep?session_id=<uuid>&rep_id=R-01&pack=distributor_orders&token=<DEMO_TOKEN>`
(`pack` is `delivery_cod` with `rep_id=D-01` for the second pack.)

Two frame types on the same socket:
- **Binary frames**: audio. Client -> server: raw PCM16 little-endian, 16 kHz, mono, 20-40 ms chunks (320-640 samples). Server -> client: raw PCM16 little-endian, 24 kHz, mono.
- **Text frames**: JSON events `{ "type": "...", ... }` as below.

## Client -> server (JSON)
| type | fields | meaning |
|---|---|---|
| `start` | `{pack, rep_id, device, language?}` | begin the session. Server answers `session.ready`. `language` is the language chosen on the rep screen: `en`, `hi`, `ta`, `hinglish` or `tanglish`. It sets the language of the WhatsApp messages the order sends and is stored on the approval. Absent or unknown means `en`. It does not change the language the agent speaks. |
| `speech_end` | `{client_ts}` (ms epoch) | client VAD detected the rep stopped speaking. Used for `first_audio_ms`. |
| `noise` | `{level_db, snr_db}` every 500 ms | ambient level estimate. Feeds confidence rules. |
| `text` | `{text}` | typed fallback input (dev/testing only). |
| `audio.started` | `{client_ts, last_voiced_ts?, output_latency_ms?}` (ms epoch, one client clock) | the first sample of an agent reply began playing. With `last_voiced_ts` (the rep's last voiced chunk before this reply) the server computes last-spoken-word to audible reply without clock skew. `output_latency_ms` is the browser's reported output latency, if available. Sent once per agent reply; the server only records it (trace). |
| `undo` | `{order_id?}` | UI Undo button. Same effect as the spoken command. |
| `stop` | `{}` | end session. |

## Server -> client (JSON)
| type | fields | meaning |
|---|---|---|
| `session.ready` | `{session_id, model, pack}` | ready to stream audio. |
| `transcript.user` | `{text, lang, final}` | input transcription. `lang` e.g. `hi-en`, `en`, `ta-en`. |
| `transcript.agent` | `{text, final}` | output transcription. |
| `audio.flush` | `{}` | the rep interrupted: drop queued playback now. |
| `draft.update` | `{draft}` | full draft object (see below). Sent after every draft change. |
| `slot.flag` | `{slot, reason, options?}` | low-confidence or ambiguous slot to highlight. |
| `approval.update` | `{approval_id, status}` | `pending` / `approved` / `rejected`. |
| `order.update` | `{order_id, status}` | `confirmed` / `undone` / `pending_approval` / `rejected`. May arrive for an earlier order after the rep has started another draft, then with `earlier: true` (the client must not stamp the voucher on screen with it): the owner's answer can come at any time while the session is open, and the order is then committed or rejected by the engine. |
| `latency` | `{first_audio_ms, tool_ms_total}` | after each agent turn. |
| `state` | `{value}` | `listening` / `thinking` / `speaking` / `reconnecting` / `idle`. |
| `error` | `{code, message}` | non-fatal errors. |

### Draft object
```json
{
  "draft_id": "DR-0001", "version": 2, "state": "validated",
  "customer": {"customer_id": "C-001", "name": "Sharma General Store"},
  "lines": [{"sku_id": "SKU-ATTA-10", "name": "Atta 10 kg bag", "qty": 25, "unit": "bag", "price": 420, "line_total": 10500, "confidence": 0.96}],
  "total": 12900,
  "credit": {"limit": 40000, "outstanding": 33600, "projected": 46500},
  "issues": [{"code": "CREDIT_LIMIT_EXCEEDED", "tier": "T2", "message": "..."}],
  "readback_done": false
}
```

## HTTP endpoints (besides WS)
| Method + path | purpose |
|---|---|
| `GET /health` | liveness |
| `GET /webhooks/whatsapp` | Meta webhook verification (`hub.challenge`) |
| `POST /webhooks/whatsapp` | inbound WhatsApp events (approve/reject button replies, owner "hi") |
| `POST /api/approvals/{approval_id}/resolve` | body `{decision: "approve"|"reject", by: "O-01"}`. Used by `/erp` Approvals page. |
| `POST /api/seed/reset` | dev only: reset demo data |
| `GET /api/cost/{session_id}` | token/minute usage estimate for the ROI meter |

## Rules
- The server never sends a `draft.update` that does not match Firestore state.
- `audio.flush` must be sent within one event-loop tick of the Live API `interrupted` signal.
- Binary audio is never buffered longer than 200 ms on the client.
