# Cloud Run deploy runbook (Stage 4 / WP-6.1)

One Cloud Run service serves the API, the WebSocket gateway, the WhatsApp webhook and the built web app (`/rep`).
Gemini Live runs through **Vertex AI** with the service's own identity, so no Gemini key is deployed.

Rules for this runbook
- **Every command below is run only after the owner says yes to that command.** Do not batch approvals.
- **Never link or change billing on the Gemini free-tier key project** (D-45: a $0 Prepay balance stops every key on that billing account). No command here touches billing. If a step reports that billing is off, stop and ask.
- Secret values are typed at hidden prompts in the owner's own terminal. They are never echoed, logged or passed on the command line.
- WhatsApp: deploying changes nothing in Meta. Updating the webhook URL is the owner's step (5 below). No message is sent by deploy or by the checks.

## Shape (see D-71)

| Item | Value |
|---|---|
| Region | `asia-south1` (Mumbai), same as the existing Native Firestore database (D-46) |
| Instances | min 1, **max 1**: approval waits, expiry timers and the WhatsApp reply to the voice session live in one process |
| Resources | 1 vCPU, 1 GiB, request timeout 3600 s, session affinity |
| Access | public URL. `/ws/rep` needs `DEMO_TOKEN`; the webhook checks `X-Hub-Signature-256` |
| Identity | runtime service account `vaaniflow-runtime` with `roles/datastore.user`, `roles/aiplatform.user` and per-secret `secretAccessor` |
| Gemini | `GOOGLE_GENAI_USE_VERTEXAI=true`, `GOOGLE_CLOUD_LOCATION` and `LIVE_MODEL` chosen by the probe in step 2 |

Variables (set once per shell; no secrets):

```bash
export P=<project id>              # the project that already ran SP3 (D-56), billing already linked
export R=asia-south1
export S=vaaniflow
export SA=vaaniflow-runtime@$P.iam.gserviceaccount.com
```

## 1. Read-only checks
```bash
gcloud auth list --format='value(account,status)'
gcloud config get project
gcloud billing projects describe $P --format='value(billingEnabled)'       # read only
gcloud services list --enabled --project=$P --format='value(config.name)' | grep -E 'run|firestore|secretmanager|cloudbuild|artifactregistry|aiplatform'
gcloud firestore databases list --project=$P --format='value(name,locationId,type)'
gcloud run services list --project=$P --region=$R
```
Expected: billing already enabled (SP3), a `(default)` database in `asia-south1` of type `FIRESTORE_NATIVE`, no `vaaniflow` service.

## 2. Vertex Live probe (before deploying anything)
Vertex Live model IDs and regions differ from AI Studio (D-21: untested). Check from the laptop with the owner's Application Default Credentials. The probe sends one text turn through the real session config (tools included) and prints setup time and time to first audio.
```bash
gcloud services enable aiplatform.googleapis.com --project=$P
gcloud auth application-default login
cd services/api
GOOGLE_GENAI_USE_VERTEXAI=true GOOGLE_CLOUD_PROJECT=$P GOOGLE_CLOUD_LOCATION=<location> \
  LIVE_MODEL=<vertex model id> uv run python ../../scripts/live_probe.py
```
Try `asia-south1` first, then the nearest region the Vertex locations page lists for Live (`us-central1` is the usual one). Record the working `location` and `model id`; they become `GOOGLE_CLOUD_LOCATION` and `LIVE_MODEL` below. A `404`/`not found` model error means the ID or region is wrong, not that Vertex is broken.

## 3. Identity, secrets, APIs
```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com firestore.googleapis.com --project=$P
gcloud iam service-accounts create vaaniflow-runtime --project=$P --display-name="VaaniFlow runtime"
gcloud projects add-iam-policy-binding $P --member=serviceAccount:$SA --role=roles/datastore.user --condition=None
gcloud projects add-iam-policy-binding $P --member=serviceAccount:$SA --role=roles/aiplatform.user --condition=None
```
Secrets, one per value. Run each line in your own terminal and type the value at the hidden prompt:
```bash
for N in DEMO_TOKEN WA_PHONE_NUMBER_ID WA_ACCESS_TOKEN WA_VERIFY_TOKEN WA_APP_SECRET OWNER_WHATSAPP; do
  (read -rs -p "$N: " V && printf '\n' >&2 && test -n "$V" && printf '%s' "$V" \
    | gcloud secrets create vaaniflow-$N --project=$P --replication-policy=automatic --data-file=-)
  gcloud secrets add-iam-policy-binding vaaniflow-$N --project=$P --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
done
```
If a secret already exists, `create` fails and nothing is overwritten.
Optional `OWNER_TOKEN` (secret `vaaniflow-OWNER_TOKEN`, same pattern): the owner's credential for `POST /api/approvals/{id}/resolve`, separate from the rep's `DEMO_TOKEN`. Without it that endpoint is closed and approvals resolve only from the WhatsApp tap.

Optional `MCP_TOKEN`: the bearer token for the read-only MCP endpoint `POST /mcp` (stateless streamable HTTP, JSON). It serves only `find_customer`, `find_sku`, `list_customers`, `stock_check` and `recent_orders`, from an engine with no Firestore client. Without `MCP_TOKEN` the route answers 404 and no engine is built. It is separate from `DEMO_TOKEN` and `OWNER_TOKEN`; neither opens it. Clients send `Authorization: Bearer <token>`. Local check: set `MCP_TOKEN` in the shell that starts uvicorn, then `claude mcp add --transport http vaaniflow http://127.0.0.1:8080/mcp --header "Authorization: Bearer $MCP_TOKEN"`. Not set on Cloud Run yet.

Ops agent (S6): `OPS_MCP_TOKEN` (bearer for `POST /mcp/ops`, which serves only `get_order`, `credit_exposure`, `list_pending_approvals`; 404 when unset, separate from `MCP_TOKEN`), `OPS_MODEL` (a text model your key can use; no default, nothing is hard-coded), and `OWNER_TOKEN` for `POST /api/ops/ask`. The agent calls its own `/mcp/ops` on `127.0.0.1:$PORT` unless `OPS_MCP_URL` is set. Missing `OPS_MODEL` or `OPS_MCP_TOKEN` gives 503 naming the variable. Check: `OWNER_TOKEN=... uv run python ../../scripts/ops_check.py http://127.0.0.1:8080 --project demo-no-project`. Not set on Cloud Run yet; the Cloud Run check completes S6 (WP-6.1).

## 3b. Firestore indexes (the emulator does not enforce them; Cloud Firestore does)
Without the `orders` index the first draft fails with `FailedPrecondition` and the rep session closes with `INTERNAL_ERROR`. The three indexes in `firestore.indexes.json`:
```bash
gcloud firestore indexes composite create --project=$P --database='(default)' --collection-group=orders --query-scope=collection --field-config=field-path=customer_id,order=ascending --field-config=field-path=created_at,order=descending
gcloud firestore indexes composite create --project=$P --database='(default)' --collection-group=trace_events --query-scope=collection --field-config=field-path=session_id,order=ascending --field-config=field-path=ts,order=ascending
gcloud firestore indexes composite create --project=$P --database='(default)' --collection-group=approvals --query-scope=collection --field-config=field-path=status,order=ascending --field-config=field-path=created_at,order=ascending
gcloud firestore indexes composite list --project=$P --database='(default)'     # wait for READY
```
`create` waits for the build; if the shell times out the index is still created, so check with `list`.

## 4. Build and deploy
From the repo root. The root `Dockerfile` builds the web app and the API; `.gcloudignore` keeps `.env*`, tests and docs out of the upload, except `docs/AGENT_PROMPT.md` and `contracts/`, which the API reads at runtime (`tests/test_image_layout.py` guards this).
```bash
gcloud run deploy $S --project=$P --region=$R --source=. --allow-unauthenticated \
  --service-account=$SA --cpu=1 --memory=1Gi --min=1 --max=1 --timeout=3600 --session-affinity \
  --set-env-vars=GCP_PROJECT_ID=$P,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=$P,GOOGLE_CLOUD_LOCATION=<location>,LIVE_MODEL=<model id> \
  --set-secrets=DEMO_TOKEN=vaaniflow-DEMO_TOKEN:latest,WA_PHONE_NUMBER_ID=vaaniflow-WA_PHONE_NUMBER_ID:latest,WA_ACCESS_TOKEN=vaaniflow-WA_ACCESS_TOKEN:latest,WA_VERIFY_TOKEN=vaaniflow-WA_VERIFY_TOKEN:latest,WA_APP_SECRET=vaaniflow-WA_APP_SECRET:latest,OWNER_WHATSAPP=vaaniflow-OWNER_WHATSAPP:latest
export URL=$(gcloud run services describe $S --project=$P --region=$R --format='value(status.url)')
curl -s $URL/health        # {"status":"ok"}
```
`FIRESTORE_EMULATOR_HOST` must stay unset on Cloud Run. If the build fails on a Cloud Build storage permission, the SP3 README (D-40) records the scoped `storage.objectViewer` grant; ask before adding it.

## 5. Seed and point WhatsApp at the service
Seed Cloud Firestore from the laptop (create-only, fails if documents exist, never `--reset` against cloud):
```bash
cd services/api && uv run python ../../scripts/seed.py --project=$P
```
Webhook (owner, in the Meta console): Callback URL `$URL/webhooks/whatsapp`, verify token = the `WA_VERIFY_TOKEN` secret value. Send "hi" from the owner's phone to the test number first (24-hour window, SETUP section 5).

## 6. Deployed checks
Typed check without a commit: `read -rs DEMO_TOKEN; export DEMO_TOKEN`, then from `services/api`: `uv run python ../../scripts/cloud_check.py $URL`. Errors in the log show only the exception class (`gcloud logging read '... textPayload:"Rep session ended"'`).
1. `GET $URL/health` returns ok; `$URL/rep` loads.
2. Typed session from `/rep` with the demo token: "Sharma ji 5 bag 10 kilo atta" then "haan". Expect a verified order ID.
3. Vertex Live from inside Cloud Run: open a voice session on a phone over mobile data and check `session.ready` carries the Vertex model.
4. Approval: golden-path order (₹12,900, C-001). **One real WhatsApp send to the owner, only with the owner's explicit OK for that run.**

## 7. Web screens on Cloud Firestore (D-75)
`/erp` and `/trace` read Firestore from the browser; the API tells the page which database via `GET $URL/api/web-config`. Three things are needed once, each only after the owner says yes to that command:
1. **Rules.** The browser reads only the collections in `firestore.rules`. Deploy them: `firebase deploy --only firestore:rules --project=$P` (needs the Firebase CLI logged in). Until then Cloud Firestore keeps whatever rules it has (locked mode would show "Couldn't load" on `/erp`).
2. **Web API key (only if the page cannot read without one).** Create a browser key restricted to Firestore, then `gcloud run services update $S --project=$P --region=$R --update-env-vars=FIREBASE_WEB_API_KEY=<key>`. The key is a public identifier, not a secret. Try without it first.
3. **Owner token for the ERP buttons.** Same pattern as section 3, secret `vaaniflow-OWNER_TOKEN`, then `--update-secrets=OWNER_TOKEN=vaaniflow-OWNER_TOKEN:latest`. Without it the Approve/Reject buttons answer "owner approval is turned off"; the WhatsApp tap still works.
Check: open `$URL/erp` (orders, customers and stock appear, "Live" chip) and `$URL/trace` after a session.

Known gaps: expiry timers are in-process; a restart loses a pending approval's timer.

## Teardown (owner asks first)
```bash
gcloud run services update $S --project=$P --region=$R --min=0        # stop idle cost
gcloud run services delete $S --project=$P --region=$R                # remove the service
```

## 8. Conversation logging (rehearsal only)
`TRACE_CONVERSATION=true` makes the gateway store what the rep and the agent said in `trace_events`, shown on `/trace` (D-81). Those events are readable by anyone (demo rules, D-75), so turn it on for a rehearsal and remove it before recording the demo or submitting:
```bash
gcloud run services update $S --project=$P --region=$R --update-env-vars=TRACE_CONVERSATION=true
gcloud run services update $S --project=$P --region=$R --remove-env-vars=TRACE_CONVERSATION
```

## 9. Ops agent (S6) on Cloud Run
Completes S6 (WP-6.1). Same rules as the top of this file: each command only after the owner says yes to it. A source deploy with `--update-secrets` and `--update-env-vars` adds to what the service already has; it does not replace it (do **not** use `--set-secrets`, it would drop `OWNER_TOKEN`). `ORDER_TOOL` stays unset, so the rep's voice path is unchanged; the MCP gateways are dormant code. `MCP_TOKEN` stays unset, so `/mcp` (catalog reads) is off in the cloud; only `/mcp/ops` is turned on.

Variables: as in the top of this file (`P`, `R`, `S`, `SA`). Previous revision for rollback: `vaaniflow-00008-7cq`.

**9.1 Read only: what the service has now** (names only, no secret values)
```bash
gcloud run services describe $S --project=$P --region=$R --format='yaml(spec.template.spec.containers[0].env)' | grep -E 'name:' 
gcloud run revisions list --service=$S --project=$P --region=$R --limit=3
```

**9.2 Probe: does Vertex answer a text model in the service's location?** Uses your Application Default Credentials; one tiny request. `<LOC>` is the service's current `GOOGLE_CLOUD_LOCATION` from 9.1.
```bash
cd services/api
GOOGLE_GENAI_USE_VERTEXAI=true GOOGLE_CLOUD_PROJECT=$P GOOGLE_CLOUD_LOCATION=<LOC> \
  uv run python -c "from google import genai; c = genai.Client(); print(c.models.generate_content(model='gemini-2.5-flash', contents='Reply with the word ok').text)"
```
If it fails with a model or location error, that model is not served there: try another model name before changing anything on the service. The model that works becomes `OPS_MODEL`.

**9.3 Create the ops token** (random, never printed) and let the service read it
```bash
openssl rand -hex 24 | tr -d '\n' | gcloud secrets create vaaniflow-OPS_MCP_TOKEN --project=$P --replication-policy=automatic --data-file=-
gcloud secrets add-iam-policy-binding vaaniflow-OPS_MCP_TOKEN --project=$P --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
```

**9.4 Deploy the code and the two settings in one revision** (from the repo root, branch `wp-mcp-tool-server`)
```bash
gcloud run deploy $S --project=$P --region=$R --source=. \
  --update-secrets=OPS_MCP_TOKEN=vaaniflow-OPS_MCP_TOKEN:latest \
  --update-env-vars=OPS_MODEL=<the model from 9.2>
export URL=$(gcloud run services describe $S --project=$P --region=$R --format='value(status.url)')
curl -s $URL/health        # {"status":"ok"}
```

**9.5 Measured check against Cloud Firestore** (read-only on the data; the agent makes only read calls). `OWNER_TOKEN` is read into your shell without printing:
```bash
export OWNER_TOKEN=$(gcloud secrets versions access latest --secret=vaaniflow-OWNER_TOKEN --project=$P)
cd services/api && uv run python ../../scripts/ops_check.py $URL --project=$P
```
Expect the same checks as the local run. "Every pending approval is named" is measured only if an approval is pending; creating one on the cloud sends a real WhatsApp message to the owner, so do that only with the owner's explicit OK for that run.

**9.6 Roll back or turn it off**
```bash
gcloud run services update-traffic $S --project=$P --region=$R --to-revisions=vaaniflow-00008-7cq=100     # previous code
gcloud run services update $S --project=$P --region=$R --remove-env-vars=OPS_MODEL --remove-secrets=OPS_MCP_TOKEN   # ops route back to 404
```
