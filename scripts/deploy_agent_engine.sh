#!/usr/bin/env bash
# Deploy the MediProof investigator agent to Vertex AI Agent Engine and let Gemini Enterprise call it.
# Usage (Cloud Shell, repo root):  ./scripts/deploy_agent_engine.sh
set -euo pipefail
P=$(gcloud config get-value project 2>/dev/null)
if [ -z "$P" ] || ! gcloud projects describe "$P" >/dev/null 2>&1; then
  echo "ERROR: no usable project set. Run: gcloud projects list   then   gcloud config set project <PROJECT_ID>"
  exit 1
fi
N=$(gcloud projects describe "$P" --format='value(projectNumber)')
URL=$(gcloud run services describe mediproof --region us-central1 --format='value(status.url)')
echo "Project $P · MediProof API $URL"

cat > agent_engine/mediproof_investigator/.env <<ENV
GOOGLE_GENAI_USE_VERTEXAI=true
MEDIPROOF_API_URL=${URL}
AGENT_MODEL=gemini-3.5-flash
AGENT_LOCATION=global
ENV

gcloud services enable aiplatform.googleapis.com discoveryengine.googleapis.com >/dev/null
pip install --quiet --user "google-adk>=2.16.0" httpx >/dev/null 2>&1
export PATH="$HOME/.local/bin:$PATH"

echo "== Deploying to Agent Engine (5-10 minutes)"
adk deploy agent_engine --project="$P" --region=us-central1 \
  --display_name="MediProof Investigator" \
  --description="Answers questions about suspected counterfeit and diversion cases and files approved regulator reports." \
  --update_if_exists agent_engine/mediproof_investigator

echo "== Allowing Gemini Enterprise to call the agent"
gcloud beta services identity create --service=discoveryengine.googleapis.com --project="$P" >/dev/null 2>&1 || true
for ROLE in roles/aiplatform.user roles/aiplatform.viewer; do
  gcloud projects add-iam-policy-binding "$P" --condition=None --quiet \
    --member="serviceAccount:service-${N}@gcp-sa-discoveryengine.iam.gserviceaccount.com" --role="$ROLE" >/dev/null
done

ID=$(curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://us-central1-aiplatform.googleapis.com/v1/projects/${P}/locations/us-central1/reasoningEngines" \
  | python3 -c "import sys,json; e=[x for x in json.load(sys.stdin).get('reasoningEngines',[]) if x.get('displayName')=='MediProof Investigator']; print(e[0]['name'].split('/')[-1] if e else '')")
echo ""
echo "Done. Paste this into Gemini Enterprise > your app > Agents > Add agent > Custom agent via Agent Engine:"
echo "https://us-central1-aiplatform.googleapis.com/v1/projects/${P}/locations/us-central1/reasoningEngines/${ID}"
