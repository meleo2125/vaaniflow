# SP3 Cloud Run spike

The standalone FastAPI service exposes `GET /health`, `/ws/echo`, `/ws/live-probe` and `GET /probe/firestore`. The laptop client uses `X-Demo-Token` over TLS. Local runs also accept `?token=` for synthetic credentials. Cloud Run records request URLs, so keep credentials out of deployed URLs. The echo browser handshake can carry the token in a WebSocket subprotocol header. [Cloud Run request logging](https://docs.cloud.google.com/run/docs/logging)

## Local verification

From the repo root:

```bash
cd services/api
uv run ruff format . && uv run ruff check --fix . && uv run pytest
DEMO_TOKEN=synthetic-sp3-local PORT=8080 uv run python spikes/sp3/main.py
```

In another terminal from `services/api`:

```bash
DEMO_TOKEN=synthetic-sp3-local uv run python ../../scripts/sp3_client.py http://127.0.0.1:8080
```

The tests use fake upstreams for Gemini and Firestore. The loopback client verifies actual binary WebSocket transport and frame cadence.

## Cloud deployment

Run from the repo root in Bash. Use the project ID from `GCP_PROJECT_ID`, the existing Mumbai Native Firestore database, and the model configured in `LIVE_MODEL`. The spike owner approves each cloud change before execution.

```bash
set +x
export CLOUDSDK_CORE_DISABLE_FILE_LOGGING=true
read -r -p 'GCP project ID: ' SP3_PROJECT
read -r -p 'LIVE_MODEL: ' SP3_MODEL
SP3_REGION=asia-south1
SP3_SERVICE=vaaniflow-sp3
SP3_RUNTIME="vaaniflow-sp3-runtime@${SP3_PROJECT}.iam.gserviceaccount.com"
SP3_FIRESTORE_IAM="title=sp3-default-firestore,expression=resource.name == 'projects/${SP3_PROJECT}/databases/(default)'"
SP3_PROJECT_NUMBER="$(gcloud projects describe "$SP3_PROJECT" --format='value(projectNumber)')"
SP3_SECRET_IAM="title=sp3-secret-access,expression=resource.name == 'projects/${SP3_PROJECT_NUMBER}/secrets/vaaniflow-sp3-demo-token/versions/1' || resource.name == 'projects/${SP3_PROJECT_NUMBER}/secrets/vaaniflow-sp3-google-api-key/versions/1'"
SP3_SOURCE_BUCKET="run-sources-${SP3_PROJECT}-${SP3_REGION}"
SP3_BUILD_IAM="title=sp3-build-source,expression=resource.type == 'storage.googleapis.com/Object' && resource.name.startsWith('projects/_/buckets/${SP3_SOURCE_BUCKET}/objects/services/${SP3_SERVICE}/')"
```

If sign-in or billing needs action, run `gcloud auth login` and check `gcloud billing projects describe "$SP3_PROJECT" --format='value(billingEnabled)'`. To activate billing yourself, select an account from `gcloud billing accounts list --filter=open=true` and run `gcloud billing projects link "$SP3_PROJECT" --billing-account=BILLING_ACCOUNT_ID`.

Create the runtime identity and grant the scoped roles. The Firestore role is Google's predefined document read/write role, with the IAM condition restricting it to the existing default database. The probe uses only `sp3_scratch`.

```bash
gcloud iam service-accounts create vaaniflow-sp3-runtime --project="$SP3_PROJECT" --display-name="VaaniFlow SP3 runtime"
gcloud projects add-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_RUNTIME" --role=roles/datastore.user --condition="$SP3_FIRESTORE_IAM"
```

In your own terminal, enter each value at its hidden prompt. Each command streams the value directly to Secret Manager. The published service uses the first version of each spike-specific secret.

```bash
(read -rs -p 'DEMO_TOKEN: ' SP3_VALUE && printf '\n' >&2 && test -n "$SP3_VALUE" && printf '%s' "$SP3_VALUE" | gcloud secrets create vaaniflow-sp3-demo-token --project="$SP3_PROJECT" --replication-policy=automatic --data-file=-)
(read -rs -p 'GOOGLE_API_KEY: ' SP3_VALUE && printf '\n' >&2 && test -n "$SP3_VALUE" && printf '%s' "$SP3_VALUE" | gcloud secrets create vaaniflow-sp3-google-api-key --project="$SP3_PROJECT" --replication-policy=automatic --data-file=-)
gcloud projects add-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_RUNTIME" --role=roles/secretmanager.secretAccessor --condition="$SP3_SECRET_IAM"
```

Check the default Cloud Build identity using `gcloud builds get-default-service-account --project="$SP3_PROJECT" --region="$SP3_REGION"` and use its returned email as `SP3_BUILD_SA`. In the spike project its existing Editor role included every permission in Cloud Run Builder except `storage.objects.get`. The additional grant below permits reads of build archives under the SP3 source prefix in the regional staging bucket. [Cloud Run source deployment](https://docs.cloud.google.com/run/docs/deploying-source-code)

```bash
gcloud projects add-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_BUILD_SA" --role=roles/storage.objectViewer --condition="$SP3_BUILD_IAM" --format=none
```

Source deploy uses the Dockerfile in this folder. The upload and image allowlists contain only its three build files. Cloud Run source deploy can create the `cloud-run-source-deploy` Artifact Registry repository and its regional `run-sources-*` staging bucket. Check current resources first so cleanup can identify which were created by SP3.

```bash
gcloud run deploy "$SP3_SERVICE" --project="$SP3_PROJECT" --region="$SP3_REGION" \
  --source=services/api/spikes/sp3 --allow-unauthenticated --service-account="$SP3_RUNTIME" \
  --cpu=1 --memory=512Mi --cpu-throttling --min=0 --max=2 --timeout=3600 --session-affinity \
  --no-deploy-health-check --set-env-vars="LIVE_MODEL=$SP3_MODEL" \
  --set-secrets=DEMO_TOKEN=vaaniflow-sp3-demo-token:1,GOOGLE_API_KEY=vaaniflow-sp3-google-api-key:1 \
  --quiet

SP3_URL="$(gcloud run services describe "$SP3_SERVICE" --project="$SP3_PROJECT" --region="$SP3_REGION" --format='value(status.url)')"
```

## Measure from the laptop

Run each client command from the repo root. The echo, Live and Firestore commands prompt for the token with input hidden when `DEMO_TOKEN` is absent from the process environment.

```bash
(cd services/api && uv run python ../../scripts/sp3_client.py "$SP3_URL" --probe health)
(cd services/api && uv run python ../../scripts/sp3_client.py "$SP3_URL")
(cd services/api && uv run python ../../scripts/sp3_client.py "$SP3_URL" --probe live)
(cd services/api && uv run python ../../scripts/sp3_client.py "$SP3_URL" --probe firestore)
```

- **Cold and warm health requests.** Leave the service idle at minimum 0. Wait for the Cloud Run container instance count to show zero and then send a single health request from the laptop. Record the client request time, instance ID and app uptime. Check the service's startup latency metric and system log for a new instance started by autoscaling, then send a second health request as a warm control. Set service minimum to 1, wait for a ready idle instance, then repeat a fresh health request on the same laptop. Report the end-to-end health time and the container startup metric separately. [Cloud Run monitoring](https://docs.cloud.google.com/run/docs/monitoring)
- **Echo and hold.** The client sends 100 sequential 640-byte requests and reports nearest-rank p50 and p95 round-trip. It then opens a fresh socket, sends 30,000 frames on a 20 ms schedule, validates each echo and pings at 600 seconds. For a failure, correlate the timestamp and close codes with Cloud Run request status and system events. Treat a missing close frame as inconclusive on cause. [Cloud Run WebSockets](https://docs.cloud.google.com/run/docs/triggering/websockets)
- **Live and Firestore.** The Live probe reports SDK session setup and send-to-first-audio separately. SP1's 558.5–614 ms used real audio with a client speech-end event, so the results compare reachability and order of magnitude. Firestore reports sequential per-RPC p50 and p95 for 20 writes and 20 reads, including each phase's first call. Cleanup deletes the probe's documents in a single batch.
- **Phone browser.** Run the following snippet from the phone browser console while it is open on the service's `/health` page. Enter the token in the browser prompt. It must be a valid WebSocket subprotocol token, such as hex or unpadded base64url.

```js
const ws = new WebSocket(
  'wss://' + location.host + '/ws/echo',
  ['sp3', 'sp3.' + prompt('Demo token')],
);
ws.binaryType = 'arraybuffer';
ws.onopen = () => ws.send(new Uint8Array(640));
ws.onmessage = ({data}) => { alert(`Echo: ${data.byteLength} bytes`); ws.close(); };
ws.onerror = () => alert('Echo failed');
```

Change the minimum for the warm measurement, then reset it to zero as soon as the sample is recorded.

```bash
gcloud run services update "$SP3_SERVICE" --project="$SP3_PROJECT" --region="$SP3_REGION" --min=1
gcloud run services update "$SP3_SERVICE" --project="$SP3_PROJECT" --region="$SP3_REGION" --min=0
```

## Teardown

Execute each applicable command after approval. Preserve the existing Firestore database. A successful Firestore probe deletes its own documents. If the probe reports failed cleanup, check `sp3_scratch` before teardown.

```bash
gcloud run services delete "$SP3_SERVICE" --project="$SP3_PROJECT" --region="$SP3_REGION"
gcloud projects remove-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_RUNTIME" --role=roles/datastore.user --condition="$SP3_FIRESTORE_IAM"
gcloud projects remove-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_RUNTIME" --role=roles/secretmanager.secretAccessor --condition="$SP3_SECRET_IAM"
gcloud secrets delete vaaniflow-sp3-demo-token --project="$SP3_PROJECT"
gcloud secrets delete vaaniflow-sp3-google-api-key --project="$SP3_PROJECT"
gcloud iam service-accounts delete "$SP3_RUNTIME" --project="$SP3_PROJECT"
```

If SP3 created the entire source-deploy repository or staging bucket, delete it after checking it contains only SP3 artifacts. For a shared repository or bucket, delete only the SP3 image or the exact SP3 objects. If the staging bucket has soft deletion, clear it on the dedicated bucket before removing its objects. Revoke the build role if SP3 added it.

```bash
gcloud artifacts repositories delete cloud-run-source-deploy --project="$SP3_PROJECT" --location="$SP3_REGION"
gcloud storage buckets update "gs://$SP3_SOURCE_BUCKET" --project="$SP3_PROJECT" --clear-soft-delete
gcloud storage rm --recursive "gs://$SP3_SOURCE_BUCKET" --project="$SP3_PROJECT"
gcloud projects remove-iam-policy-binding "$SP3_PROJECT" --member="serviceAccount:$SP3_BUILD_SA" --role=roles/storage.objectViewer --condition="$SP3_BUILD_IAM"
```
