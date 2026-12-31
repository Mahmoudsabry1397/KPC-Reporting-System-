# KPC-Reporting-System-

## WhatsApp archive and weekly exports (TXT / Markdown)

The Streamlit interface accepts both `.txt` WhatsApp exports and `.md` Markdown exports for the historical archive and the current weekly extract. Upload the complete archive in the **Historical WhatsApp chat archive** field; upload only the current reporting week's extract in **Weekly WhatsApp chat export(s)**. The archive is saved separately from weekly inputs when team storage is configured.

Markdown exports are parsed using their date headings (for example `## December 21, 2026`) and timestamped message headings (for example `[6:21 AM] **You:**`). Daily Surveillance Summary messages are also extracted into the Excel check file under **Daily status evidence**. These are explicitly treated as daily status checkpoints, not as proof that a well was stopped continuously for the entire 24-hour period. Exact shutdown durations still require the actual shutdown and restart timestamps from the daily downtime records.
