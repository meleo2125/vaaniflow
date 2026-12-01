# SETUP

Do these once. Items marked **(human)** need a person with an account. Everything else Claude Code can do. Check the official docs for current version numbers and console labels, they change.

## 0. Accounts and eligibility (human)
- Hack2skill dashboard: register the team and upload the idea deck by 3 Dec 2026, 11:59 PM IST (D-56).
- Eligibility requires working professionals with an official company-domain email and a LinkedIn URL. Confirmation for all three members is pending (OQ-4).
- Use the team's free-trial Google Cloud project in section 6 until the organisers provision Gemini Enterprise and the $100 credits after shortlisting (D-56, OQ-3).
- Meta developer account (for WhatsApp Cloud API), one person is enough.

## 1. Tools (laptop)
Python 3.12, `uv`, Node 20+, `gcloud` CLI, Firebase CLI (`firebase-tools`), `ffmpeg`, `cloudflared` (or `ngrok`), git.
Run `git config core.hooksPath .githooks` once per clone from the repository root.

## 2. Environment variables (`.env`, git-ignored; copy from `.env.example`)
```
# Gemini
LIVE_MODEL=                      # decided in spike SP1 (e.g. a Live native-audio model id)
TEXT_MODEL=                      # model for the Ops agent / non-live calls
GOOGLE_GENAI_USE_VERTEXAI=FALSE  # FALSE = Gemini Developer API, TRUE = Vertex AI
GOOGLE_API_KEY=                  # only when VERTEXAI=FALSE
GOOGLE_CLOUD_PROJECT=            # only when VERTEXAI=TRUE
GOOGLE_CLOUD_LOCATION=           # region supported for the Live model (check in SP1)

# App
DEMO_TOKEN=change-me
PUBLIC_BASE_URL=http://localhost:8080
FIRESTORE_EMULATOR_HOST=localhost:8081   # unset in cloud
GCP_PROJECT_ID=

# WhatsApp Cloud API
WA_PHONE_NUMBER_ID=
WA_ACCESS_TOKEN=
WA_APP_SECRET=
WA_VERIFY_TOKEN=change-me
OWNER_WHATSAPP=                  # E.164, the owner's phone (added as a test recipient)
RETAILER_WHATSAPP=               # E.164, a second phone to play Sharma ji (optional)
```
Never commit `.env`. In Cloud Run, load secrets from Secret Manager.

## 3. Local run
```
firebase emulators:start --only firestore            # port 8081 in firebase.json
cd services/api && uv sync && uv run python ../../scripts/seed.py --reset
cd services/api && uv run uvicorn app.main:app --reload --port 8080
cd apps/web && npm install && npm run dev            # http://localhost:5173
cloudflared tunnel --url http://localhost:8080       # prints https://xxxx.trycloudflare.com for the webhook
```

### Typed order check

Start the API with `LIVE_MODEL`, `DEMO_TOKEN`, and the Gemini credential in its private environment. Point `FIRESTORE_EMULATOR_HOST` at the local emulator, and use the same project ID for seeding, the API, and `/erp`.

If the emulator was restarted without saved data, seed the empty project before connecting. From `services/api`, run `FIRESTORE_EMULATOR_HOST=127.0.0.1:8081 uv run python ../../scripts/seed.py --project demo-no-project` for the default local demo project.

Open `http://localhost:5173/rep`, enter the demo token, and start a typed session. On the baseline seed, type “Sharma ji 5 bag 10 kilo atta”. After the read-back, type “nahi, 6 bag”. After the updated read-back, type “haan”. A successful run displays the verified order ID and shows the order in `/erp`.
### Local voice preview

Open `http://localhost:5173/voice-check.html` with `npm run dev` and click **Start microphone**. Vite uses `DEMO_TOKEN` from its process environment or the repository-root `.env` for the local WebSocket proxy. Start the API with the same value, for example by adding `--env-file ../../.env` to the Uvicorn command from `services/api`. Restart both servers after changing the value. For a noisy room, select **Hold-to-talk mode** before starting. Hold the button while speaking and release when finished. The browser sends silence outside each press.

Mic access in the browser requires HTTPS or `localhost`. For a phone test use the tunnel or the Cloud Run URL.

## 4. Gemini access
- **Prototyping:** Gemini API in Google AI Studio is allowed with ADK (D-56). Set `GOOGLE_GENAI_USE_VERTEXAI=FALSE` and provide `GOOGLE_API_KEY` through the environment.
- **Cloud:** SP3 verified the Gemini Developer API from Cloud Run using a free-tier key from Secret Manager (D-45). The final deployment and demo must run on Google Cloud (D-56). Select the model and backend through environment variables. Verify Vertex AI access and model availability before switching to it.

## 5. WhatsApp Cloud API (D-06)
1. (human) developers.facebook.com -> Create App -> type Business -> add the WhatsApp product. You get a **test phone number** and a temporary access token (expires in about 24 hours; for a longer one create a System User token, see Meta docs).
2. Add up to five recipient phone numbers under the test number's "To" list and verify each with the code. Owner's phone is mandatory. Add a second phone for the retailer if you have one.
3. Copy `Phone number ID` -> `WA_PHONE_NUMBER_ID`, the token -> `WA_ACCESS_TOKEN`, App secret (App settings -> Basic) -> `WA_APP_SECRET`.
4. Webhook: Configuration -> Callback URL = `<PUBLIC_BASE_URL>/webhooks/whatsapp`, Verify token = `WA_VERIFY_TOKEN`, subscribe to the `messages` field. The backend answers the `hub.challenge` handshake (`GET`) and validates `X-Hub-Signature-256` (HMAC SHA-256 with the app secret) on every `POST`.
5. **24-hour service window trick:** free-form and interactive messages are allowed only within 24 hours after the recipient last messaged the number. Before each recording or demo, send "hi" **from the owner's phone and the retailer's phone to the test number**. Then buttons and Hindi confirmations work without a template.
6. Interactive reply buttons: message type `interactive`, `interactive.type = "button"`, up to three `reply` buttons (title max 20 characters). Button ids: `approve:AP-0007`, `reject:AP-0007`. The webhook gets `messages[].interactive.button_reply.id`.
7. Subscribe the app to the test sender's WhatsApp Business Account and confirm the app appears in the subscription readback (`/{WABA-ID}/subscribed_apps`). In SP2 real taps arrived only after the account-level subscription (D-35).
8. Test with `scripts/wa_test.py`. Tap Approve on the verified owner's phone and confirm the real reply reaches the webhook.

## 6. Google Cloud deploy (WP-6.1)

- SP3 used the team's own project `gen-lang-client-0871814180` on a free-trial billing account. The five APIs enabled for the deployment were Cloud Run (`run.googleapis.com`), Firestore (`firestore.googleapis.com`), Secret Manager (`secretmanager.googleapis.com`), Cloud Build (`cloudbuild.googleapis.com`) and Artifact Registry (`artifactregistry.googleapis.com`).
- The default Firestore database is in Native mode in `asia-south1` (Mumbai), the same region as the SP3 Cloud Run service. For cloud runs, comment out `FIRESTORE_EMULATOR_HOST` in any local environment file used to launch against cloud resources and leave it unset on Cloud Run.
- Secret Manager supplied credentials to Cloud Run. Use `DEMO_TOKEN` to authenticate demo endpoints and keep its value out of deployed URLs. In SP3, `/health` was public and the echo, Live and Firestore probes required the demo token (D-41).
- Keep project, region, model and backend settings env-driven so the move to the organisers' environment is a configuration change (D-56). The [SP3 runbook](../services/api/spikes/sp3/README.md) records the verified deployment steps for the spike.
- For the prototype deployment, use a 60-minute Cloud Run request timeout and session affinity for WebSockets. Use one minimum instance during recording. Build `apps/web` and serve it with FastAPI or Firebase Hosting. Set Firestore security rules from `contracts/firestore_schema.md` and deploy with `firebase deploy --only firestore:rules`.

## 7. Tools Claude Code should install on first run
`uv add fastapi uvicorn[standard] google-adk google-genai firebase-admin httpx rapidfuzz pydantic pydantic-settings pytest pytest-asyncio ruff pyyaml`
`npm i react react-dom react-router-dom firebase` and dev: `vite typescript @types/react @types/react-dom`.
Pin whatever versions resolve and record them in `CLAUDE.md` "Commands".

## 8. Gemini Enterprise registration after shortlisting (S6)
The read-only ADK Ops agent is a committed Google Cloud deliverable. Follow the organisers' provisioning instructions to verify app access and registration requirements after shortlisting (D-56, OQ-3).
