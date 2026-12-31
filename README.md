# KPC-Reporting-System-
## Daily Surveillance Summary downtime evidence

The Streamlit app accepts an optional **Daily Surveillance Summary downtime workbook**. Upload it in the new uploader. The workbook must contain a `Raw stopped windows` sheet with `Well`, `From`, and `To` columns. Adjacent / overlapping daily stopped windows for the same well are merged into one continuous event. The event boundaries remain the timestamps in the daily reports; the tool does not invent a separate stop or restart time.

If the workbook contains a `Weekly overview check` sheet, rows whose `Review` text flags a conflict / verification are held for manual reconciliation and are not silently applied. The Word report shows these wells in a reconciliation table, and the Excel check file includes `Daily Summary events` and `Daily Summary conflicts` sheets. Daily Summary evidence never treats missing sensor, surface, or power telemetry as downtime.

For Streamlit Cloud, commit the complete repository structure (including `tool/daily_summary.py` and `settings/assets/`) and keep `app.py` as the app entry point.


### Weekly MD screenshots and downtime extraction
Upload the Weekly WhatsApp Markdown export (`.md`) in the weekly chat uploader. The tool reads Daily Surveillance Summary text and scans Markdown/HTML-linked screenshots and image assets with Tesseract OCR for explicit Shutdown Events rows. No separate downtime workbook or manual From/To entry is required. For Streamlit Cloud, `packages.txt` installs Tesseract. If the Markdown export replaces screenshots with plain `[Image]` placeholders and does not include image links or image bytes, the screenshot pixels are not present in the file and cannot be OCR-read; export the MD with its referenced media folder preserved.
