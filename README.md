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

## What it does

| Step | What happens | Where in the code |
|---|---|---|
| 1. Talk + show | Mic audio (16 kHz PCM) and camera frames (1 fps) stream to Gemini 3.8 Live | `static/field.js`, `app/live.py` |
| 2. Read the code | Phone decodes QR / DataMatrix; server parses real GS1 formats (Digital Link, element string, FNC1) and validates the GTIN check digit | `app/gs1.py` |
| 3. Read-back | Agent repeats lot and serial character by character; user can interrupt and correct ("nahi, lot 2219") | system prompt in `app/live.py` |
| 4. Verify (parallel) | GS1 registry check, lot and distribution check, serial history (copied-code detection), fake-variant markers and regulator alerts run concurrently | `app/tools.py` `verify_pack` |
| 5. Decide | CONSISTENT / SUSPECT / UNCERTAIN, spoken in the user's language | `app/tools.py` |
| 6. Act | `create_case` only after a spoken yes; `cancel_case` undo window; `request_human_review` for unreadable packs or noise | `app/tools.py` |
| 7. Human in the loop | Investigator approves or rejects the regulator report, or sends the sample to a lab, in the console | `static/console.*`, `app/main.py` |
| 8. Investigate | India hotspot map (counterfeit vs diversion) and **Ask Gemini** (Gemini 3.5 Flash) answering questions over cases and scans | `app/insights.py`, `static/console.js` |
| 9. Measure | Voice response latency, verification time, automation rate, metered cost per scan | `app/live.py` `Meter`, `/api/metrics` |

## Architecture

```
Phone browser (field app)                     Cloud Run (FastAPI)                       Google Cloud
 mic 16 kHz PCM  ─┐                    ┌──────────────────────────────┐
 camera 1 fps JPG ├── WebSocket ──────►│ live.py  bridge + meter       │── Live API ──► Gemini 3.8 Live (Vertex AI)
 QR/DataMatrix    ┘                    │ tools.py verify_pack (4 checks│                 native audio, vision,
 agent audio 24 kHz ◄──────────────────│          in parallel), cases  │◄── tool calls ── function calling
                                       │ gs1.py   GS1 parser + GTIN    │── optional ──► Verified by GS1 API
 Investigator console ◄── REST ───────►│ store.py memory / Firestore   │── optional ──► Firestore
                                       └──────────────────────────────┘
```

## Run locally (5 minutes)

```bash
git clone https://github.com/<you>/mediproof.git && cd mediproof
cp .env.example .env          # set GOOGLE_CLOUD_PROJECT, or use a GEMINI_API_KEY
gcloud auth application-default login   # only for the Vertex AI option
./run_local.sh                # runs tests, then serves http://localhost:8080
```

Open `http://localhost:8080/?code=mediproof2026` on your laptop (Chrome), and `/console` in a second tab.
QR auto-detection uses the browser's BarcodeDetector (Chrome on Android and macOS). Elsewhere, use **Paste code**.

## Deploy to Cloud Run

From Google Cloud Shell (it already has `gcloud`):

```bash
git clone https://github.com/<you>/mediproof.git && cd mediproof
./deploy.sh <YOUR_PROJECT_ID> mediproof2026
```

The script enables the APIs, gives the Cloud Run service account the Vertex AI User role, and deploys with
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
python -m pytest -q      # GS1 parsing, verification rules, case/undo flow, REST API, and the Live bridge with a fake session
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
- No patient data is collected. Audio is streamed for the live session only.
- Prototype uses a fictional brand and mock records.

## License

MIT
