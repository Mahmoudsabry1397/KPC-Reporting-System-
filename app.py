"""Streamlit front end for the weekly report tool.

Run locally:      streamlit run app.py
Streamlit Cloud:  set the main file path to  app.py
Secrets (Streamlit Cloud > Manage app > Settings > Secrets):
    APP_PASSWORD      = "choose a password"            (optional, recommended)
    GITHUB_TOKEN      = "github_pat_..."               (team storage, see README)
    GITHUB_DATA_REPO  = "your-user/KPC-Reporting-data"  (a separate PRIVATE repository)
    GITHUB_DATA_BRANCH = "main"                        (optional)
"""
import os
import shutil
import sys
import tempfile
import threading
import traceback

import streamlit as st

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

REQUIRED = ["main.py", "requirements.txt",
            "tool/config.py", "tool/readers.py", "tool/analysis.py", "tool/charts.py", "tool/pump.py",
            "tool/report.py", "tool/performance_workbook.py", "tool/dyna.py", "tool/store.py", "settings/rules.xlsx", "settings/wells_master.xlsx",
            "settings/pump_curves.xlsx", "settings/assets/cover_bg.png", "settings/assets/logo_weatherford.png",
            "settings/assets/logo_khalda.png", "settings/assets/logo_foresite.png"]
_missing = [f for f in REQUIRED if not os.path.exists(os.path.join(BASE, f))]
if _missing:
    st.error("The repository is incomplete. These files are missing next to app.py "
             "(names are case-sensitive and folders must keep their structure):")
    st.code("\n".join(_missing))
    st.write("Files found next to app.py:")
    st.code("\n".join(sorted(os.listdir(BASE))))
    st.stop()
try:
    import main as tool_main  # noqa: E402  (main.py in this folder)
    from tool import store  # noqa: E402
except Exception:
    st.error("The tool could not be loaded. Details:")
    st.code(traceback.format_exc())
    st.stop()

LOCK = threading.Lock()
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

st.set_page_config(page_title="Weekly Surveillance Report", page_icon=None, layout="centered")


def _secret(name):
    try:
        v = st.secrets.get(name)
        return str(v) if v is not None else None
    except Exception:  # no secrets configured
        return None


pw = _secret("APP_PASSWORD")
if pw:
    entered = st.text_input("Password", type="password")
    if entered != pw:
        st.stop()

sync = None
try:
    sync = store.GitHubSync.from_secrets(_secret)
except Exception as e:  # noqa
    st.warning(f"Team storage could not be set up: {e}")

st.title("Weekly Surveillance Report")
st.write("Upload the week's files, press **Generate report**, then download the Word report and the check file.")
if sync:
    st.caption("Team storage is ON: pump reports, dynamometer cards and the wells list are saved for the whole team.")
else:
    st.warning("Team storage is not configured: uploaded pump reports, dynamometer cards and the historical chat archive "
               "are not retained between sessions. Upload the historical archive again for each run, or configure team storage.")

st.subheader("1. Weekly data")
XL = ["csv", "xlsx", "xlsm"]
esp_files = st.file_uploader("ESP data from Foresite (Excel or CSV; every sheet is read; several files allowed)",
                             accept_multiple_files=True, type=XL, key="esp")
rrl_files = st.file_uploader("RRL data from Foresite (Excel or CSV)", accept_multiple_files=True, type=XL, key="rrl")
nf_files = st.file_uploader("NF data from Foresite (Excel or CSV)", accept_multiple_files=True, type=XL, key="nf")
test_file = st.file_uploader("Well test sheet (Excel)", type=["xlsx", "xlsm"], key="test")
st.caption("Upload the complete historical WhatsApp export once. It is retained in team storage when GitHub team storage is enabled. Then upload the current week's extracted chat each reporting cycle.")
history_chat_file = st.file_uploader("Historical WhatsApp archive - upload once (.txt or .md)", type=["txt", "md"], key="chat_history")
chat_files = st.file_uploader("Weekly WhatsApp export / Weekly MD (contains Daily Surveillance screenshots) (.txt or .md)", accept_multiple_files=True, type=["txt", "md"], key="chat_weekly")
st.caption("The Weekly MD is scanned for Daily Surveillance Summary text and embedded/linked screenshots. Downtime and runtime are calculated automatically from available operational evidence.")
weekly = [(f, "ESP__") for f in (esp_files or [])] + [(f, "RRL__") for f in (rrl_files or [])] + \
         [(f, "NF__") for f in (nf_files or [])] + ([(test_file, "TEST__")] if test_file else []) + \
         [(f, "WEEKLY_CHAT__") for f in (chat_files or [])]
have_data = bool(esp_files or rrl_files or nf_files)


st.subheader("2. Optional files")
pdfs = st.file_uploader(
    "ForeSite ESP analysis reports (PDF) - optional. Upload a new one after a workover or pump change; "
    "the well is detected from the report and older reports are kept as history.",
    accept_multiple_files=True, type=["pdf"])

dynas = st.file_uploader(
    "RRL dynamometer card screenshots - optional. Put the well name in the file name (for example "
    "BERENICE-08.png). If you upload nothing for a well, the last uploaded card is used; if there is none, "
    "the report is made without it.",
    accept_multiple_files=True, type=["png", "jpg", "jpeg"])

with st.expander("Settings files (optional) - use these instead of the stored versions"):
    up_rules = st.file_uploader("rules.xlsx", type=["xlsx"], key="rules")
    up_master = st.file_uploader("wells_master.xlsx", type=["xlsx"], key="master")
    up_curves = st.file_uploader("pump_curves.xlsx", type=["xlsx"], key="curves")

if weekly or history_chat_file:
    st.write("Files selected: " + ", ".join(f"{lab or 'chat'}: {n}" for lab, n in (
        ("ESP", len(esp_files or [])), ("RRL", len(rrl_files or [])), ("NF", len(nf_files or [])),
        ("well test", 1 if test_file else 0), ("weekly chat", len(chat_files or [])),
        ("historical archive", 1 if history_chat_file else 0))))

if st.button("Generate report", type="primary", disabled=not have_data):
    logs, result, notes = [], None, []
    try:
        with st.spinner("Building the report - this can take a minute or two..."):
            with tempfile.TemporaryDirectory() as work:
                inp, out, sett, data = (os.path.join(work, d) for d in ("input", "output", "settings", "data"))
                shutil.copytree(os.path.join(BASE, "settings"), sett)
                os.makedirs(inp)
                os.makedirs(data)
                if sync:
                    n = sync.pull(data)
                    logs.append(f"Team storage: {n} stored file(s) loaded")
                elif os.path.isdir(os.path.join(BASE, "data")):
                    shutil.copytree(os.path.join(BASE, "data"), data, dirs_exist_ok=True)
                before = store.snapshot(data)
                if history_chat_file is not None:
                    history_ext = os.path.splitext(history_chat_file.name)[1].lower() or ".txt"
                    history_path = os.path.join(data, "chat_history", "master" + history_ext)
                    os.makedirs(os.path.dirname(history_path), exist_ok=True)
                    with open(history_path, "wb") as fh:
                        fh.write(history_chat_file.getbuffer())
                    logs.append("Historical WhatsApp archive uploaded and saved for this run.")
                for f, prefix in weekly + [(x, "") for x in list(pdfs or []) + list(dynas or [])]:
                    with open(os.path.join(inp, prefix + os.path.basename(f.name)), "wb") as fh:
                        fh.write(f.getbuffer())
                for up, dest in ((up_rules, os.path.join(sett, "rules.xlsx")),
                                 (up_curves, os.path.join(sett, "pump_curves.xlsx")),
                                 (up_master, os.path.join(data, "settings", "wells_master.xlsx"))):
                    if up is not None:
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        with open(dest, "wb") as fh:
                            fh.write(up.getbuffer())
                with LOCK:
                    paths = tool_main.main(inp, out, sett, logs.append, data)
                if paths:
                    docx_path, xlsx_path, performance_path = paths
                    result = {"docx": (os.path.basename(docx_path), open(docx_path, "rb").read()),
                              "xlsx": (os.path.basename(xlsx_path), open(xlsx_path, "rb").read()),
                              "performance": (os.path.basename(performance_path), open(performance_path, "rb").read())}
                    mp = os.path.join(data, "settings", "wells_master.xlsx")
                    if os.path.exists(mp):
                        result["master"] = open(mp, "rb").read()
                    changed = store.changed_files(before, store.snapshot(data))
                    if sync and changed:
                        try:
                            saved, skipped, errors = sync.push(data, changed)
                            notes.append(f"Saved {saved} new file(s) to team storage."
                                         + (f" {skipped} already existed." if skipped else ""))
                            if errors:
                                notes.append("Some files could not be saved: " + "; ".join(errors))
                        except Exception as e:  # noqa
                            notes.append(f"The report was built, but saving to team storage failed: {e}")
        st.session_state["logs"], st.session_state["result"], st.session_state["notes"] = logs, result, notes
        if result is None:
            st.error("No Foresite data was found in the ESP / RRL / NF files. Check that the files are the Foresite exports.")
    except Exception:
        st.session_state["logs"], st.session_state["result"], st.session_state["notes"] = logs, None, []
        st.error("The tool stopped with an error. Details are below - send them together with the input files.")
        st.code(traceback.format_exc())

res = st.session_state.get("result")
if res:
    st.success("Report ready.")
    for n in st.session_state.get("notes", []):
        st.info(n)
    st.download_button("Download Word report", res["docx"][1], file_name=res["docx"][0], mime=DOCX_MIME)
    st.download_button("Download check file (Excel)", res["xlsx"][1], file_name=res["xlsx"][0], mime=XLSX_MIME)
    st.download_button("Download editable Wells Performance + Charts (Excel)", res["performance"][1],
                       file_name=res["performance"][0], mime=XLSX_MIME)
    st.caption("Edit the blue cells in the editable performance workbook. Downtime/uptime hours and lift-type charts recalculate from the table.")
    if "master" in res and not sync:
        st.download_button("Download updated wells_master.xlsx (new wells added)", res["master"],
                           file_name="wells_master.xlsx", mime=XLSX_MIME)
        st.caption("Team storage is off, so keep this file and upload it under Settings next time.")
if st.session_state.get("logs"):
    with st.expander("Run log"):
        st.code("\n".join(st.session_state["logs"]))
