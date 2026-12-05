#!/usr/bin/env bash
# Deploy MediProof to Cloud Run (run from Cloud Shell or a machine with gcloud installed).
# Usage: ./deploy.sh <PROJECT_ID> [DEMO_CODE]
set -euo pipefail
PROJECT_ID="${1:?Usage: ./deploy.sh <PROJECT_ID> [DEMO_CODE]}"
DEMO_CODE="${2:-mediproof2026}"
REGION="us-central1"
SERVICE="mediproof"

if [ "$PROJECT_ID" = "mediproof2026" ] || ! gcloud projects describe "$PROJECT_ID" >/dev/null 2>&1; then
  echo "ERROR: '$PROJECT_ID' is not a Google Cloud project you can use. Find yours with: gcloud projects list"
  echo "Then run: gcloud config set project <PROJECT_ID>   and   ./deploy.sh <PROJECT_ID> mediproof2026"
  exit 1
fi
gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

# New projects: the default compute service account builds the container (Cloud Build) and runs the
# service (Cloud Run), so it needs build permissions plus permission to call Gemini on Vertex AI.
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for ROLE in roles/cloudbuild.builds.builder roles/serviceusage.serviceUsageConsumer \
            roles/storage.objectAdmin roles/artifactregistry.writer roles/logging.logWriter \
            roles/run.builder roles/aiplatform.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${SA}" \
    --role="$ROLE" --condition=None --quiet >/dev/null
done
echo "Permissions granted. Waiting 60 s for them to take effect..."
sleep 60

# Optional cloud features created by scripts/provision.sh (Firestore, evidence bucket, BigQuery, Pub/Sub,
# Vertex AI Search, GS1 key in Secret Manager). Without the file the app runs fully in memory.
EXTRA_ENV=""
SECRETS_FLAG=()
if [ -f .mediproof.env ]; then
  while IFS='=' read -r KEY VALUE; do
    [ -z "$KEY" ] && continue
    if [ "$KEY" = "GS1_SECRET" ]; then SECRETS_FLAG=(--set-secrets "GS1_API_KEY=${VALUE}:latest"); continue; fi
    EXTRA_ENV="${EXTRA_ENV},${KEY}=${VALUE}"
  done < .mediproof.env
  echo "Using cloud features from .mediproof.env:${EXTRA_ENV}"
fi
if [ -n "${GS1_VERIFY_URL:-}" ]; then EXTRA_ENV="${EXTRA_ENV},GS1_VERIFY_URL=${GS1_VERIFY_URL}"; fi

gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --timeout 3600 \
  --session-affinity \
  --min-instances 1 \
  --max-instances 1 \
  --memory 1Gi \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=gemini-3.8-live,DEMO_CODE=${DEMO_CODE},MAX_SESSION_SECONDS=300,MAX_CONCURRENT_SESSIONS=3,AGENT_MODEL=gemini-3.5-flash,AGENT_LOCATION=global${EXTRA_ENV}" \
  "${SECRETS_FLAG[@]}"

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
echo ""
echo "Field app : ${URL}/?code=${DEMO_CODE}"
echo "Console   : ${URL}/console"
echo "Agents    : ${URL}/api/agents"
