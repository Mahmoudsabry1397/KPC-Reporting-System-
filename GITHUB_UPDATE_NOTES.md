# GitHub update notes — 31 Dec 2026

This is a complete repository snapshot. Replace the files in the existing GitHub repository with the contents of this folder (keep the folder structure), then commit and push.

## New daily downtime input

In the Streamlit app, upload the optional Daily Surveillance Summary workbook. It must contain a `Raw stopped windows` worksheet with `Well`, `From`, and `To` columns. Adjacent / overlapping daily windows for a well are merged. The app does not OCR screenshots; upload the structured workbook created from the Daily Surveillance Summary tables.

If `Weekly overview check` contains a row whose `Review` text includes conflict / verify / reconcile / review, that well is held for manual reconciliation. Wells in the daily workbook that are absent from the current ForeSite input are also listed for review and are not added automatically.

## Validation

- `python -m compileall -q .` passed.
- `pytest -q` passed (1 test).
- End-to-end smoke test generated a Word report and Excel check workbook from the supplied sample ForeSite exports plus the Daily Summary workbook.
- MENES-31 daily stopped windows merged to one 168-hour event; resulting allocation was 168 downtime / 0 uptime / 0 unknown hours.

## Deploy

On Streamlit Community Cloud, keep `app.py` as the Main file path. Commit all files and folders, especially `tool/daily_summary.py`, `settings/assets/`, and `tests/`.
