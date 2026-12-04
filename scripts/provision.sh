#!/usr/bin/env bash
# One-time Google Cloud setup for the full MediProof stack. Safe to re-run.
# Usage (Cloud Shell, from the repo root):  ./scripts/provision.sh <PROJECT_ID> [GS1_API_KEY]
#
# Creates:  Firestore (cases survive restarts) · Cloud Storage bucket (photo + audio evidence)
#           BigQuery dataset + tables (Looker Studio) · Pub/Sub topic + subscription (case alerts)
#           Secret Manager secret for the GS1 API key (optional) · Vertex AI Search app (intel search)
# Writes .mediproof.env, which deploy.sh reads to switch these features on.
set -uo pipefail
PROJECT_ID="${1:?Usage: ./scripts/provision.sh <PROJECT_ID> [GS1_API_KEY]}"
GS1_KEY="${2:-}"
REGION="us-central1"
BUCKET="${PROJECT_ID}-mediproof-evidence"
DATASET="mediproof"
TOPIC="mediproof-alerts"

gcloud config set project "$PROJECT_ID" >/dev/null
echo "== Enabling APIs"
gcloud services enable firestore.googleapis.com bigquery.googleapis.com pubsub.googleapis.com \
  storage.googleapis.com secretmanager.googleapis.com discoveryengine.googleapis.com aiplatform.googleapis.com

PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
echo "== Granting the Cloud Run service account access"
for ROLE in roles/datastore.user roles/bigquery.dataEditor roles/bigquery.jobUser roles/pubsub.publisher \
            roles/storage.objectAdmin roles/secretmanager.secretAccessor roles/discoveryengine.viewer \
            roles/aiplatform.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${SA}" \
    --role="$ROLE" --condition=None --quiet >/dev/null && echo "  $ROLE"
done

echo "== Firestore"
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 \
  || gcloud firestore databases create --location="$REGION" --type=firestore-native

echo "== Cloud Storage bucket gs://${BUCKET}"
gcloud storage buckets describe "gs://${BUCKET}" >/dev/null 2>&1 \
  || gcloud storage buckets create "gs://${BUCKET}" --location="$REGION" --uniform-bucket-level-access \
       --public-access-prevention

echo "== BigQuery ${DATASET}.scans / ${DATASET}.cases"
bq --location=US show "${PROJECT_ID}:${DATASET}" >/dev/null 2>&1 || bq --location=US mk -d "${PROJECT_ID}:${DATASET}"
bq show "${PROJECT_ID}:${DATASET}.scans" >/dev/null 2>&1 || bq mk --table --time_partitioning_field at \
  "${PROJECT_ID}:${DATASET}.scans" \
  scan_id:STRING,at:TIMESTAMP,city:STRING,brand:STRING,gtin:STRING,lot:STRING,serial:STRING,expiry:STRING,verdict:STRING,category:STRING,reasons:STRING,source:STRING,read_confidence:STRING,total_ms:FLOAT,engine:STRING,second_read_agrees:BOOLEAN,has_photo:BOOLEAN,session_id:STRING
bq show "${PROJECT_ID}:${DATASET}.cases" >/dev/null 2>&1 || bq mk --table "${PROJECT_ID}:${DATASET}.cases" \
  case_id:STRING,created_at:TIMESTAMP,updated_at:TIMESTAMP,scan_id:STRING,status:STRING,brand:STRING,lot:STRING,serial:STRING,city:STRING,category:STRING,report_status:STRING,regulator:STRING,triage_minutes:FLOAT
# Latest state of every case (the cases table is an append-only event log), for Looker Studio
bq query --use_legacy_sql=false --quiet "CREATE OR REPLACE VIEW \`${PROJECT_ID}.${DATASET}.cases_latest\` AS
  SELECT * EXCEPT(rn) FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY case_id ORDER BY updated_at DESC) rn
  FROM \`${PROJECT_ID}.${DATASET}.cases\`) WHERE rn = 1" >/dev/null

echo "== Pub/Sub ${TOPIC}"
gcloud pubsub topics describe "$TOPIC" >/dev/null 2>&1 || gcloud pubsub topics create "$TOPIC"
gcloud pubsub subscriptions describe "${TOPIC}-investigators" >/dev/null 2>&1 \
  || gcloud pubsub subscriptions create "${TOPIC}-investigators" --topic="$TOPIC" --message-retention-duration=7d

SECRET_LINE=""
if [ -n "$GS1_KEY" ]; then
  echo "== Secret Manager gs1-api-key"
  gcloud secrets describe gs1-api-key >/dev/null 2>&1 || gcloud secrets create gs1-api-key --replication-policy=automatic
  printf '%s' "$GS1_KEY" | gcloud secrets versions add gs1-api-key --data-file=-
  SECRET_LINE="GS1_SECRET=gs1-api-key"
fi

echo "== Vertex AI Search (intel)"
SEARCH_LINE=""
pip install --quiet --user google-cloud-discoveryengine >/dev/null 2>&1
if GOOGLE_CLOUD_PROJECT="$PROJECT_ID" python3 scripts/setup_search.py "$PROJECT_ID"; then
  SEARCH_LINE="VERTEX_SEARCH_ENGINE=mediproof-intel-engine"
else
  echo "  Vertex AI Search setup failed; the app will use keyword search instead."
fi

cat > .mediproof.env <<EOF
STORE=firestore
EVIDENCE_BUCKET=${BUCKET}
BQ_DATASET=${DATASET}
PUBSUB_TOPIC=${TOPIC}
${SEARCH_LINE}
${SECRET_LINE}
EOF
echo ""
echo "Done. Settings saved to .mediproof.env:"
cat .mediproof.env
echo "Now run: ./deploy.sh ${PROJECT_ID}"
