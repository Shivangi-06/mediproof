# Unit economics per scan

Prices are configurable in `.env` and should be checked against the current Google Cloud pricing page.
Defaults: Gemini 3.8 Live audio input $0.005/min, audio output $0.018/min, video input ~$0.002/min.

## Typical scan (about 60 seconds of conversation)
| Item | Assumption | Cost (USD) |
|---|---|---|
| Live audio input | 60 s listening | 0.0050 |
| Live audio output | 15 s of agent speech | 0.0045 |
| Camera frames | ~10 s of video at 1 fps | 0.0003 |
| Verification checks | ADK ParallelAgent of 4 deterministic check agents, no LLM call | ~0 |
| Second read of the photo | extraction_agent, Gemini 3.5 Flash: 1 image (258 tokens) + prompt in, ~150 tokens out | ~0.002 |
| Evidence + data | Photo (~60 KB) + 8 s audio (~256 KB) in Cloud Storage, 1 BigQuery row, 1 Firestore doc | <0.0001 |
| Cloud Run | One warm instance (min-instances 1) shared across scans | ~0.001 |
| **Total per scan** | | **≈ $0.013 (about ₹1.1)** |

Per **case** (only suspect packs that the rep confirms): case_agent writes three regulator drafts
(~1,500 output tokens) ≈ $0.02. Ask Gemini questions in the console cost about $0.005 each.
Token counts come from the model's usage metadata; prices from the Vertex AI pricing page
(Gemini 3.5 Flash, global, input $1.50 per 1M tokens; images count as 258 tokens). Check before quoting.

The console meters the real number for every session (audio seconds in and out, frames sent) and shows
*Est. cost per scan*. Use that measured figure in the submission.

## Business model
- Price to the pharma brand owner: ₹5 to ₹10 per check, or a per-brand annual subscription.
- Gross margin per check at ₹5: about 80%.
- Example: 2,000 field reps × 5 checks a day × 250 days = 2.5 million checks a year, so cloud cost is roughly
  ₹25 lakh a year against revenue of ₹1.25 to 2.5 crore.
- Value side: one avoided counterfeit or diversion incident on a high-value brand (recalls, lost sales,
  compensation, reputation) is worth far more than the annual running cost.

## Cost controls already in the prototype
- Sessions capped at 5 minutes and 3 concurrent (`MAX_SESSION_SECONDS`, `MAX_CONCURRENT_SESSIONS`).
- Camera frames only at 1 fps and only while a session is live.
- Verification is deterministic code (four ADK check agents), so the verdict itself needs no model call;
  the only extra model call per scan is the photo second read, run in the background after the voice reply.
- `USE_GEMINI_AGENTS=0` turns off the photo second read and Gemini-written drafts (template drafts remain).
