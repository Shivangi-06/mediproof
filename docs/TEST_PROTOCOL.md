# Field test protocol (answers the judges' feedback)

Goal: show that camera label reading and Hinglish barge-in work in realistic chemist-shop conditions.
Takes about 45 minutes with one phone, one laptop or second phone, and the three printed demo packs.

## Setup
- Deployed app open on your phone: `<URL>/?code=<DEMO_CODE>`; console open on the laptop.
- Background noise: play "busy Indian market ambience" from YouTube on the laptop speaker at normal speaking volume,
  about 1 metre from the phone.
- Packs A, B and C from `demo/labels.pdf`, stuck on empty medicine boxes. Optional: 2 real strips from home to check
  that plain-text lot/expiry printing is read.

## Conditions (run each pack in each condition)
| ID | Lighting | Noise |
|---|---|---|
| L1 | Bright tubelight, glare on the pack | Quiet |
| L2 | Bright tubelight, glare on the pack | Market noise |
| L3 | Dim corner (no direct light) | Market noise |
| L4 | Phone torch on | Market noise |

## Per run, record
1. **Code read:** did the agent get lot and serial right on first read-back? (Y/N)
2. **Correction:** say a wrong character on purpose once per condition ("nahi, lot 2219"). Was it corrected? (Y/N)
3. **Barge-in:** interrupt the agent mid-sentence in Hinglish. Did it stop within about a second and respond to you? (Y/N)
4. **Verdict:** correct for the pack? (Y/N)
5. **Voice response time:** from the latency badge in the app (ms).
6. **Exception path (L3 only):** cover half the code. Did it ask to re-scan, then send to human review? (Y/N)

## Results table (paste into the deck and the README)
| Metric | Result |
|---|---|
| Lot/serial read correctly on first try | __ / 12 |
| Spoken corrections applied | __ / 4 |
| Barge-ins handled | __ / 4 |
| Correct verdicts | __ / 12 |
| Median voice response time | ____ ms |
| Exception path triggered correctly | __ / 3 |
| Estimated cost per scan (console) | $ ____ |

Report the real numbers, including failures. Judges trust measured, honest results.
