# Investigator agent on Vertex AI Agent Engine + Gemini Enterprise

The console's **Ask Gemini** box runs `investigator_agent`, an ADK `LlmAgent` with tools
(list cases, get a case, recent scans, city hotspots, intel search, KPIs; and, only when the investigator asks, read a draft, approve a report, send a sample to the lab). The same agent is packaged in
`agent_engine/mediproof_investigator/` so a brand-protection team can use it from Agent Engine or the
Gemini Enterprise app. Its tools read the live MediProof service over HTTPS.

## 1. Try it locally
```bash
pip install google-adk httpx
cp agent_engine/mediproof_investigator/.env.example agent_engine/mediproof_investigator/.env   # set MEDIPROOF_API_URL
adk web agent_engine          # open the dev UI, pick mediproof_investigator
```

## 2. Deploy to Agent Engine (Cloud Shell)

One command does all of it: `./scripts/deploy_agent_engine.sh`. Manual steps:
```bash
cd ~/mediproof
cp agent_engine/mediproof_investigator/.env.example agent_engine/mediproof_investigator/.env
# edit .env: MEDIPROOF_API_URL=<your Cloud Run URL>
pip install --user google-adk
adk deploy agent_engine --project=$(gcloud config get-value project) --region=us-central1 \
  --display_name="MediProof Investigator" agent_engine/mediproof_investigator
```
The command prints the resource name
`projects/PROJECT_NUMBER/locations/us-central1/reasoningEngines/ENGINE_ID`. Test it in
Console → Vertex AI → Agent Engine → MediProof Investigator → Playground.

## 3. Add it to the Gemini Enterprise app (needs a Gemini Enterprise app, e.g. the free trial)
1. Give the Discovery Engine service account `Vertex AI User` and `Vertex AI Viewer` (IAM → tick
   "Include Google-provided role grants" → search *Discovery Engine*).
2. Console → **Gemini Enterprise** → your app → **Agents → Add agent → Custom agent via Agent Engine**.
3. Name: `MediProof Investigator`. Description: *Answers questions about suspected counterfeit and
   diversion cases found by MediProof field reps.* Paste the reasoning-engine resource path. Create.
4. Open the Gemini Enterprise web app, pick the agent, ask: *"Which open cases are diversion, and where?"*

The agent and the Gemini Enterprise app must be in the same project.
