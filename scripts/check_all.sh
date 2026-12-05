#!/usr/bin/env bash
# One-shot health check of the whole MediProof deployment. Prints PASS / FAIL / WARN per item.
# Usage (Cloud Shell, repo root):  ./scripts/check_all.sh
# Side effect: runs one sample check (pack B, no photo or audio), which appears in the console like a quick check.
set -uo pipefail
P=$(gcloud config get-value project 2>/dev/null)
REGION=us-central1
PASS=0; FAIL=0; WARN=0
ok()   { echo "  PASS  $*"; PASS=$((PASS+1)); }
bad()  { echo "  FAIL  $*"; FAIL=$((FAIL+1)); }
warn() { echo "  WARN  $*"; WARN=$((WARN+1)); }
js()   { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)" 2>/dev/null; }

echo "== Project"
if [ -n "$P" ] && gcloud projects describe "$P" >/dev/null 2>&1; then ok "project $P"; else
  bad "no usable project set: gcloud config set project <PROJECT_ID>"; exit 1; fi
TOKEN=$(gcloud auth print-access-token)

echo "== Cloud Run app"
URL=$(gcloud run services describe mediproof --region $REGION --format='value(status.url)' 2>/dev/null)
[ -n "$URL" ] && ok "service URL $URL" || { bad "Cloud Run service 'mediproof' not found"; exit 1; }
H=$(curl -s "$URL/api/health")
[ "$(echo "$H" | js 'd.get("ok")')" = "True" ] && ok "health ($(echo "$H" | js 'd.get("model")'))" || bad "health: $H"
curl -s "$URL/" | grep -q "Try a sample" && ok "field app has sample-pack buttons" || bad "field app is an old version: redeploy"
curl -s "$URL/console" | grep -q "Agent team" && ok "console loads" || bad "console"
curl -s -o /dev/null -w "%{http_code}" "$URL/sw.js" | grep -q 200 && ok "PWA service worker" || warn "PWA service worker missing"

echo "== Agents and Google Cloud services (from /api/agents)"
A=$(curl -s "$URL/api/agents")
for k in adk adk_verification gemini_agents; do
  [ "$(echo "$A" | js "d.get('$k')")" = "True" ] && ok "$k" || bad "$k is off"; done
[ "$(echo "$A" | js 'd["cloud"]["store"]')" = "firestore" ] && ok "Firestore store" || bad "store is not firestore (run scripts/provision.sh, redeploy)"
for k in evidence_bucket bigquery pubsub vertex_search_engine; do
  v=$(echo "$A" | js "d['cloud'].get('$k')"); [ -n "$v" ] && [ "$v" != "None" ] && ok "$k = $v" || bad "$k not configured"; done
[ "$(echo "$A" | js 'd["cloud"]["gs1_live_api"]')" = "True" ] && ok "GS1 live API" || warn "GS1 live API off (needs a GS1 India key; adapter is ready)"

echo "== End-to-end sample check (pack B: copied serial)"
R=$(curl -s -X POST "$URL/api/verify" -H 'Content-Type: application/json' \
  -d '{"product_name":"Oncavia","lot":"OX2291","serial":"5H7Q88K2","city":"Aminabad, Lucknow","source":"health_check"}')
V=$(echo "$R" | js 'd["verdict"]'); E=$(echo "$R" | js 'd.get("engine")'); T=$(echo "$R" | js 'd.get("total_ms")')
[ "$V" = "SUSPECT" ] && ok "verdict SUSPECT in ${T} ms" || bad "verdict: $R"
[[ "$E" == adk:* ]] && ok "checks ran as ADK ParallelAgent ($E)" || bad "engine: $E"
sleep 8
A=$(curl -s "$URL/api/agents")
echo "  INFO  instance counters: bigquery_rows=$(echo "$A" | js 'd["cloud"]["bigquery_rows"]'), pubsub_messages=$(echo "$A" | js 'd["cloud"]["pubsub_messages"]') (per instance; the real proof is the BigQuery and Pub/Sub checks below)"
LE=$(echo "$A" | js 'd["cloud"]["last_error"]'); [ "$LE" = "None" ] && ok "no cloud errors" || bad "last_error: $LE"

echo "== Vertex AI Search and Ask Gemini (investigator agent)"
S=$(curl -s "$URL/api/intel/search?q=OX2219")
[ "$(echo "$S" | js 'd["engine"]')" = "vertex_ai_search" ] && ok "Vertex AI Search answers ($(echo "$S" | js 'len(d["results"])') results)" || bad "search engine: $(echo "$S" | js 'd["engine"]')"
Q=$(curl -s -X POST "$URL/api/ask" -H 'Content-Type: application/json' -d '{"question":"How many suspect scans are there and in which cities?"}')
M=$(echo "$Q" | js 'd.get("model","")')
[[ "$M" == *investigator_agent* ]] && ok "Ask Gemini answered by $M" || warn "Ask Gemini used fallback ($M)"

echo "== Data in Google Cloud"
N=$(bq query --use_legacy_sql=false --format=csv --quiet "SELECT COUNT(*) FROM \`$P.mediproof.scans\`" 2>/dev/null | tail -1)
[[ "$N" =~ ^[0-9]+$ ]] && [ "$N" -gt 0 ] && ok "BigQuery table mediproof.scans has $N rows" || bad "BigQuery query failed or empty"
MSG=$(gcloud pubsub subscriptions pull mediproof-alerts-investigators --limit 1 --auto-ack --format='value(message.attributes.type)' 2>/dev/null)
[ -n "$MSG" ] && ok "Pub/Sub subscription received '$MSG'" || warn "no Pub/Sub message waiting (may already have been pulled)"
gcloud storage buckets describe "gs://${P}-mediproof-evidence" >/dev/null 2>&1 && ok "evidence bucket exists (private)" || bad "evidence bucket missing"
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 && ok "Firestore database exists" || bad "Firestore database missing"

echo "== Agent Engine and Gemini Enterprise"
RE=$(curl -s -H "Authorization: Bearer $TOKEN" \
  "https://$REGION-aiplatform.googleapis.com/v1/projects/$P/locations/$REGION/reasoningEngines")
RID=$(echo "$RE" | js '[x["name"] for x in d.get("reasoningEngines",[]) if x.get("displayName")=="MediProof Investigator"][0]')
if [ -n "$RID" ]; then
  ok "Agent Engine: $RID"
  OUT=$(curl -s -m 120 -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
    "https://$REGION-aiplatform.googleapis.com/v1/$RID:streamQuery?alt=sse" \
    -d '{"class_method":"stream_query","input":{"user_id":"health-check","message":"How many cases are open? One line."}}')
  echo "$OUT" | grep -q '"text"' && ok "Agent Engine agent answered a test question" || warn "Agent Engine test query gave no text (check Agent Engine > Playground): ${OUT:0:200}"
else
  bad "MediProof Investigator not found on Agent Engine: run ./scripts/deploy_agent_engine.sh"
fi
N=$(gcloud projects describe "$P" --format='value(projectNumber)')
ROLES=$(gcloud projects get-iam-policy "$P" --flatten="bindings[].members" \
  --filter="bindings.members:service-${N}@gcp-sa-discoveryengine.iam.gserviceaccount.com" --format='value(bindings.role)' 2>/dev/null)
echo "$ROLES" | grep -q "roles/aiplatform.user" && ok "Gemini Enterprise can call Agent Engine (Discovery Engine SA has Vertex AI User)" \
  || bad "Discovery Engine service account lacks roles/aiplatform.user: rerun ./scripts/deploy_agent_engine.sh"
APPS=""
for LOC in global us eu; do
  HOST=discoveryengine.googleapis.com; [ "$LOC" != global ] && HOST=$LOC-discoveryengine.googleapis.com
  A2=$(curl -s -H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: $P" \
    "https://$HOST/v1/projects/$P/locations/$LOC/collections/default_collection/engines" \
    | js '", ".join(x.get("displayName","") for x in d.get("engines",[]))')
  [ -n "$A2" ] && APPS="$APPS [$LOC] $A2"
done
echo "  INFO  Gemini Enterprise / search apps in this project: ${APPS:-none found}"
echo "  CHECK Open the Gemini Enterprise web app, pick 'MediProof Investigator' and ask: Which open cases are diversion?"

echo ""
echo "Result: $PASS passed, $FAIL failed, $WARN warnings"
echo "Console: $URL/console    Field app: $URL/?code=mediproof2026"
