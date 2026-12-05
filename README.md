# MediProof

**A voice-and-vision AI investigator that catches counterfeit and diverted medicines at the chemist counter.**
Built for the *Build with Google Gemini* hackathon (PS 02: Voice-Driven Agentic Workflow Automation) on **Gemini 3.8 Live**.

A medical rep or pharmacist shows a suspect pack to their phone and talks in Hindi, Hinglish, Tamil or English.
MediProof reads the pack (camera + QR/DataMatrix), reads the details back, accepts spoken corrections, checks them
against the brand owner's records and the GS1 registry, and answers by voice in about a second. Suspect packs become
cases with evidence; any report to a regulator waits for a human investigator's approval.

> Prototype: the brand **Oncavia** and all company records are fictional mock data.
> MediProof flags *suspicion* only. A lab and a human investigator decide.

---

## Try it in 2 minutes (for judges)

| | |
|---|---|
| **Field app** (phone or laptop, allow mic) | https://mediproof-686618596954.us-central1.run.app/?code=mediproof2026 |
| **Investigator console** | https://mediproof-686618596954.us-central1.run.app/console |
| **Demo video** | see the submission form |

1. Open the field app and tap **B · Copied serial** (no printed pack needed; it sends the same GS1 code that is on
   `demo/labels.pdf`). The agent reads the lot and serial back. Say **"yes"**.
2. It answers in about a second: *suspected copy, this serial was already sold in Chennai*. Say **"yes, open a case"**.
3. In the console: the case appears with photo, audio and the agents' log; pick a regulator, **View draft**, **Approve**.
4. Tap **C · Export lot** for a diversion (a Kenya-only lot found in India), then **Global** on the console map.
5. Ask the console: *"Which open cases are diversion?"*. The same investigator agent runs in **Gemini Enterprise**
   (Agent Engine), where it can also show drafts, approve reports and request lab tests on request.

No mic? Type in the box at the bottom of the field app instead.

### How it maps to the judging criteria

| Criterion | Where to look |
|---|---|
| Use case and business impact | Real problem (WHO: ~1 in 10 medicines in LMICs substandard or falsified); buyer = pharma brand-protection teams; ₹5–10 per check vs ≈ ₹1.1 cost; `docs/UNIT_ECONOMICS.md` |
| Gemini Enterprise and agentic design | Gemini 3.8 Live voice + vision agent; 5 ADK agents (`app/agents.py`); investigator agent on Agent Engine registered in Gemini Enterprise with read + act tools (`agent_engine/`); Vertex AI Search intel |
| Product quality and execution | Live on Cloud Run; Firestore, Cloud Storage, BigQuery, Pub/Sub, Secret Manager; 28 tests; `GET /api/agents` shows every service |
| Innovation and presentation | Voice + camera read-back, parallel record checks in ~4 ms, photo second-read, counterfeit vs diversion split, human approval before any report |

---

## What it does

| Step | What happens | Where in the code |
|---|---|---|
| 1. Talk + show | Mic audio (16 kHz PCM) and camera frames (1 fps) stream to Gemini 3.8 Live | `static/field.js`, `app/live.py` |
| 2. Read the code | Phone decodes QR / DataMatrix; server parses real GS1 formats (Digital Link, element string, FNC1) and validates the GTIN check digit | `app/gs1.py` |
| 3. Read-back | Agent repeats lot and serial character by character; user can interrupt and correct ("nahi, lot 2219") | system prompt in `app/live.py` |
| 4. Verify (parallel) | `verification_agent`, an ADK **ParallelAgent**, runs four check agents at once: GS1 registry, lot and distribution, serial history (copied-code detection), fake-variant markers and regulator alerts | `app/agents.py`, `app/tools.py` |
| 5. Decide | CONSISTENT / SUSPECT / UNCERTAIN, spoken in the user's language | `app/tools.py` |
| 6. Act | `create_case` only after a spoken yes; `cancel_case` undo window; `request_human_review` for unreadable packs or noise | `app/tools.py` |
| 7. Evidence + second read | Pack photo and the last 8 s of audio are saved (Cloud Storage); `extraction_agent` (Gemini vision) re-reads the photo and flags any mismatch with the spoken read | `app/evidence.py`, `app/agents.py` |
| 8. Draft reports | `case_agent` drafts CDSCO, US FDA MedWatch and WHO GSMS reports (template fallback) | `app/agents.py` |
| 9. Human in the loop | Investigator picks the regulator and approves or rejects, or sends the sample to a lab; triage time is measured | `static/console.*`, `app/main.py` |
| 10. Investigate | India and global maps (counterfeit vs diversion, diversion routes), **Ask Gemini** = ADK `investigator_agent` with tools, also deployable to Agent Engine / Gemini Enterprise | `app/insights.py`, `agent_engine/` |
| 11. Measure + stream | Voice latency, check time, automation rate, triage time, metered cost per scan; scans and cases stream to BigQuery, case alerts to Pub/Sub | `app/live.py`, `app/cloud.py`, `/api/metrics` |

## Architecture

```
Phone (installable PWA)                 Cloud Run (FastAPI)                                     Google Cloud
 mic 16 kHz PCM  ─┐            ┌─────────────────────────────────────────────┐
 camera 1 fps    ├─WebSocket──►│ live.py   Gemini Live bridge + cost meter     │──Live API──► Gemini 3.8 Live
 QR/DataMatrix   ┘             │   tool calls ▼                                │
 agent voice ◄─────────────────│ verification_agent (ADK ParallelAgent)        │
                               │   gs1_registry · lot · serial · markers agents│──optional──► Verified by GS1 API
                               │ extraction_agent (ADK LlmAgent, vision)       │──► Gemini 3.5 Flash   (key in Secret Manager)
                               │ case_agent (ADK LlmAgent) CDSCO/FDA/WHO drafts│──► Gemini 3.5 Flash
 Investigator console ◄─REST──►│ investigator_agent (ADK LlmAgent + 5 tools)   │──► Gemini 3.5 Flash, Vertex AI Search
                               │ store · evidence · cloud sinks                │──► Firestore, Cloud Storage,
                               └─────────────────────────────────────────────┘    BigQuery (→ Looker Studio), Pub/Sub
 Gemini Enterprise app ──► Agent Engine: mediproof_investigator (same agent, reads the service over HTTPS)
```

Every cloud feature is switched on by an env var and has a fallback (memory store, keyword search, template
drafts), so the field flow never breaks. `GET /api/agents` shows what is on.

## Run locally (5 minutes)

```bash
git clone https://github.com/<you>/mediproof.git && cd mediproof
cp .env.example .env          # set GOOGLE_CLOUD_PROJECT, or use a GEMINI_API_KEY
gcloud auth application-default login   # only for the Vertex AI option
./run_local.sh                # runs tests, then serves http://localhost:8080
```

Open `http://localhost:8080/?code=mediproof2026` on your laptop (Chrome), and `/console` in a second tab.
QR auto-detection uses the browser's BarcodeDetector where available and the bundled jsQR decoder elsewhere (e.g. Chrome on Windows). **Paste code** is the manual fallback. On a phone, "Add to Home screen" installs the field app (PWA).

## Deploy to Cloud Run

From Google Cloud Shell (it already has `gcloud`):

```bash
git clone https://github.com/<you>/mediproof.git && cd mediproof
./deploy.sh <YOUR_PROJECT_ID> mediproof2026
```

For the full stack (Firestore, evidence bucket, BigQuery, Pub/Sub, Vertex AI Search, GS1 key in Secret Manager),
run this once before deploying. It writes `.mediproof.env`, which `deploy.sh` picks up:

```bash
./scripts/provision.sh <YOUR_PROJECT_ID> [GS1_API_KEY]
./deploy.sh <YOUR_PROJECT_ID> mediproof2026
```

Then see [`docs/AGENT_ENGINE.md`](docs/AGENT_ENGINE.md) (Agent Engine + Gemini Enterprise) and
[`docs/LOOKER_STUDIO.md`](docs/LOOKER_STUDIO.md) (dashboard).

The deploy script enables the APIs, gives the Cloud Run service account the roles it needs, and deploys with
WebSocket-friendly settings (`--timeout 3600 --session-affinity --max-instances 1`). Sessions are capped at
5 minutes and 3 at a time, and protected by the demo code, so judges can try it without draining credits.

## Demo packs

`python scripts/make_labels.py` creates `demo/labels.pdf`: three printable labels with real GS1 Digital Link QR codes.

| Pack | Lot | Serial | Expected result |
|---|---|---|---|
| A: genuine | OX2291 | A7K9P2M4 | Matches company records |
| B: copied code | OX2291 | 5H7Q88K2 | Suspect: serial already dispensed in Chennai |
| C: export lot | OX2219 | B3N8Q1R6 | Suspect: export-only lot found in India (diversion) + regulator alert |

The console's **Quick check without voice** buttons run the same checks without a microphone.

## Tests

```bash
python -m pytest -q      # GS1 parsing, verification rules, case/undo flow, REST API, the Live bridge with a fake
                         # session, and the ADK agent team (ParallelAgent + LlmAgents with a fake model)
```

See [`docs/TEST_PROTOCOL.md`](docs/TEST_PROTOCOL.md) for the field test (lighting, noise, Hinglish barge-in) and
[`docs/UNIT_ECONOMICS.md`](docs/UNIT_ECONOMICS.md) for cost per scan.

## GS1 and serialization: what is real

- **Real:** parsing GS1 Digital Link, bracketed and FNC1 element strings (AIs 01, 10, 11, 17, 21) and GTIN check-digit validation.
- **Real API, optional:** `GS1_VERIFY_URL` / `GS1_API_KEY` call a Verified by GS1 account (available through a GS1 member organisation such as GS1 India). Without it, a local cache stands in.
- **Mock:** the brand owner's lot, shipment and serial records (`data/seed.json`). In India the unique product identification code is set by each manufacturer, so serial truth lives in the brand owner's system; in production this connects to their serialization / EPCIS repository.

## Responsible AI

- Verdicts are worded as *suspicion*, never as "genuine" or "fake".
- Cases need a spoken yes; regulator reports need investigator approval; cases can be undone for 15 minutes.
- No patient data is collected. The pack photo and an 8-second audio snippet are kept per scan as case evidence, in a private bucket.
- Prototype uses a fictional brand and mock records.

## License

MIT
