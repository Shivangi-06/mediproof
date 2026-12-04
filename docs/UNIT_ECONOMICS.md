# Unit economics per scan

Prices are configurable in `.env` and should be checked against the current Google Cloud pricing page.
Defaults: Gemini 3.8 Live audio input $0.005/min, audio output $0.018/min, video input ~$0.002/min.

## Typical scan (about 60 seconds of conversation)
| Item | Assumption | Cost (USD) |
|---|---|---|
| Live audio input | 60 s listening | 0.0050 |
| Live audio output | 15 s of agent speech | 0.0045 |
| Camera frames | ~10 s of video at 1 fps | 0.0003 |
| Verification checks | Deterministic lookups, no extra LLM call | ~0 |
| Cloud Run + storage | Per request, scale to zero | ~0.001 |
| **Total** | | **≈ $0.011 per scan (about ₹1)** |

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
- Verification is deterministic code, so each scan needs no extra model calls.
- Cloud Run scales to zero when idle.
