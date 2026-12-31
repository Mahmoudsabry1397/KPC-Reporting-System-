# KPC-Reporting-System-
## WhatsApp message inputs (TXT and Markdown)

The Streamlit app has two separate WhatsApp inputs:

- **Complete WhatsApp message archive**: upload the full export once. The app stores it at `data/chat_history/master.txt` (the original content is preserved even when the uploaded file is `.md`). On later runs, leave this uploader empty; the stored archive is loaded automatically.
- **Weekly WhatsApp message extract(s)**: upload the current reporting week's extract on each run. One or more `.txt` or `.md` files are accepted.

Both standard WhatsApp TXT exports (`[MM/DD/YY, HH:MM] Sender: ...`) and Markdown exports with date headings (`## December 21, 2026`) and time-stamped message blocks (`[1:39 AM] **Sender:**`) are parsed. Overlapping messages are de-duplicated by timestamp, sender and text.

The complete archive is historical context; the weekly extract is the current reporting input. Message timestamps are not used as stop/restart timestamps. When the daily surveillance report contains a downtime summary with well name, From and To, those explicit interval timestamps must be used as the primary downtime evidence. The current chat parser only extracts message text and metadata; it does not OCR embedded WhatsApp images.

**Persistence:** to retain the complete archive between Streamlit Cloud sessions and share it with the team, configure the private GitHub data repository using `GITHUB_TOKEN` and `GITHUB_DATA_REPO` as described above. Without team storage, the app warns that the archive will not persist between sessions.
