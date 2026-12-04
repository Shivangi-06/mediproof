# Looker Studio dashboard (BigQuery)

After `./scripts/provision.sh` and a redeploy, every scan streams to `mediproof.scans` and every case
change to `mediproof.cases` (`mediproof.cases_latest` is a view with the current state of each case).

1. Open https://lookerstudio.google.com → **Create → Report → BigQuery** → your project → `mediproof` → `scans`.
2. Add `cases_latest` as a second data source (Resource → Manage added data sources → Add).
3. Suggested charts:
   - **Scorecards**: Record count; `COUNTIF(category = "counterfeit")`; `COUNTIF(category = "diversion")`;
     AVG `total_ms` (record check time); AVG `triage_minutes` (from `cases_latest`).
   - **Geo chart** (Dimension `city`, Geo type City, Metric Record count, filter `verdict = SUSPECT`).
   - **Time series**: `at` by day, broken down by `category`.
   - **Table**: `cases_latest` with case_id, brand, lot, city, status, report_status, regulator.
   - **Bar**: `second_read_agrees` (how often the photo read matches the spoken read: a field-test metric).
4. Share the report link in the deck / submission.

Useful query (cost and quality by city):
```sql
SELECT city, COUNT(*) scans, COUNTIF(verdict='SUSPECT') suspect, ROUND(AVG(total_ms),1) avg_check_ms,
       ROUND(100*COUNTIF(second_read_agrees)/NULLIF(COUNTIF(second_read_agrees IS NOT NULL),0)) photo_agree_pct
FROM `PROJECT.mediproof.scans` GROUP BY city ORDER BY suspect DESC;
```
