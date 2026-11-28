# SETUP

Do these once. Items marked **(human)** need a person with an account. Everything else Claude Code can do. Check the official docs for current version numbers and console labels, they change.

## 0. Accounts and eligibility (human)
- Hack2skill dashboard: team registered, idea PPT uploaded during Submission Hours (6-9 PM IST) before the giveaway cutoff in the organiser email.
- Credits: follow the organiser instructions. Confirm in writing: personal vs work email eligibility, what "Gemini Enterprise" means for judging, credit scope (see `docs/DECISIONS.md` D-11 and OQ-1).
- GCP project with billing (or credits applied). One project for the team. Add all three members as Editor.
- Meta developer account (for WhatsApp Cloud API), one person is enough.

## 1. Tools (laptop)
Python 3.12, `uv`, Node 20+, `gcloud` CLI, Firebase CLI (`firebase-tools`), `ffmpeg`, `cloudflared` (or `ngrok`), git.
Run `git config core.hooksPath .githooks` once per clone from the repository root.

## 2. Environment variables (`.env`, git-ignored; copy from `.env.example`)
```
# Gemini
LIVE_MODEL=                      # decided in spike SP1 (e.g. a Live native-audio model id)
TEXT_MODEL=                      # optional, for the Ops agent / non-live calls
GOOGLE_GENAI_USE_VERTEXAI=FALSE  # FALSE = AI Studio (dev), TRUE = Google Cloud (Agent Platform)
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
Mic access in the browser requires HTTPS or `localhost`. For a phone test use the tunnel or the Cloud Run URL.

## 4. Gemini access
- **Dev:** AI Studio API key in `GOOGLE_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI=FALSE`.
- **Demo/cloud:** `GOOGLE_GENAI_USE_VERTEXAI=TRUE`, enable the Vertex AI / Agent Platform API, `gcloud auth application-default login` locally, Cloud Run service account gets `roles/aiplatform.user`.
- Model ID and region: from SP1.

## 5. WhatsApp Cloud API (D-06)
1. (human) developers.facebook.com -> Create App -> type Business -> add the WhatsApp product. You get a **test phone number** and a temporary access token (expires in about 24 hours; for a longer one create a System User token, see Meta docs).
2. Add up to five recipient phone numbers under the test number's "To" list and verify each with the code. Owner's phone is mandatory. Add a second phone for the retailer if you have one.
3. Copy `Phone number ID` -> `WA_PHONE_NUMBER_ID`, the token -> `WA_ACCESS_TOKEN`, App secret (App settings -> Basic) -> `WA_APP_SECRET`.
4. Webhook: Configuration -> Callback URL = `<PUBLIC_BASE_URL>/webhooks/whatsapp`, Verify token = `WA_VERIFY_TOKEN`, subscribe to the `messages` field. The backend answers the `hub.challenge` handshake (`GET`) and validates `X-Hub-Signature-256` (HMAC SHA-256 with the app secret) on every `POST`.
5. **24-hour service window trick:** free-form and interactive messages are allowed only within 24 hours after the recipient last messaged the number. Before each recording or demo, send "hi" **from the owner's phone and the retailer's phone to the test number**. Then buttons and Hindi confirmations work without a template.
6. Interactive reply buttons: message type `interactive`, `interactive.type = "button"`, up to three `reply` buttons (title max 20 characters). Button ids: `approve:AP-0007`, `reject:AP-0007`. The webhook gets `messages[].interactive.button_reply.id`.
7. Test: `scripts/wa_test.py` sends a button message to `OWNER_WHATSAPP` and prints the reply from the webhook.

## 6. Google Cloud deploy (WP-6.1)
```
gcloud config set project <PROJECT_ID>
gcloud services enable run.googleapis.com firestore.googleapis.com secretmanager.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com
gcloud firestore databases create --location=<region> --type=firestore-native
# secrets
printf '%s' "$VALUE" | gcloud secrets create WA_ACCESS_TOKEN --data-file=-   # repeat for each secret
# deploy (Dockerfile in services/api)
gcloud run deploy vaaniflow-api --source services/api --region <region> --allow-unauthenticated \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=<PROJECT_ID>,GOOGLE_CLOUD_LOCATION=<loc> \
  --set-secrets WA_ACCESS_TOKEN=WA_ACCESS_TOKEN:latest,WA_APP_SECRET=WA_APP_SECRET:latest,DEMO_TOKEN=DEMO_TOKEN:latest \
  --timeout 3600 --session-affinity
```
Notes: WebSockets work on Cloud Run, set request timeout high (up to 60 minutes), enable session affinity, `min-instances=1` during recording to avoid cold starts. Web app: build `apps/web` and serve static files from FastAPI (simplest) or Firebase Hosting. Set Firestore security rules from `contracts/firestore_schema.md` and deploy with `firebase deploy --only firestore:rules`.

## 7. Tools Claude Code should install on first run
`uv add fastapi uvicorn[standard] google-adk google-genai firebase-admin httpx rapidfuzz pydantic pydantic-settings pytest pytest-asyncio ruff pyyaml`
`npm i react react-dom react-router-dom firebase` and dev: `vite typescript @types/react @types/react-dom`.
Pin whatever versions resolve and record them in `CLAUDE.md` "Commands".

## 8. Optional: Gemini Enterprise registration (S6, only after organiser confirmation)
Requirements from Google's docs at the time of writing: an existing Gemini Enterprise app, Discovery Engine API enabled, a role that includes Discovery Engine Admin, and an ADK agent deployed to Agent Runtime. Re-read the current docs and follow them. Skip entirely if the organisers say it is not needed.
