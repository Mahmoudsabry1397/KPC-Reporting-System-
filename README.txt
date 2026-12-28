WEEKLY REPORT TOOL  -  version 1.3
=================================

WHAT IT DOES
Reads the week's Foresite exports (ESP, RRL, NF), the well test sheet and the WhatsApp chat, and builds:
  1) the Word report (cover, wells summary + performance table, downtime analysis and events,
     recommended actions from the chat, one page per well with draft comments and trend charts)
  2) a CHECK file (Excel) with every downtime figure, every stop event, which well test was used,
     data coverage per channel and the chat events. Use it to verify the report before sending it.

FIRST-TIME SETUP (once)
  1. Install Python 3.10 or newer from python.org (tick "Add Python to PATH").
  2. Double-click run.bat. On the first run it installs the libraries it needs (needs internet once).

EVERY WEEK
  1. Delete the old files in the "input" folder.
  2. Copy the new files into "input". The file name decides how each file is used:
       - name contains ESP  -> ESP Foresite export (csv or xlsx, all sheets are read)
       - name contains RRL  -> RRL export          (several files per type are allowed)
       - name contains NF   -> NF export
       - name contains TEST -> well test sheet (xlsx, sheet "TEST")
       - .txt               -> WhatsApp chat export
  3. Double-click run.bat.
  4. Open the files in "output": the Word report and the *_CHECK.xlsx file.
  5. Review the report, correct what is needed, and send it.

WEB VERSION (Streamlit) - new in 1.2
  app.py is the web page: upload the files, press "Generate report", download the Word report and
  the check file. It uses the same engine as run.bat.
  Local test:      pip install -r requirements.txt   then   streamlit run app.py
  Streamlit Cloud: New app -> pick the repository -> Main file path = app.py   (NOT main.py)
  The repository must contain these items next to app.py: main.py, requirements.txt, folder "tool"
  (with 7 .py files), folder "settings" (with rules.xlsx, wells_master.xlsx, pump_curves.xlsx and the
  "assets" folder with the 4 images).
  Data safety: uploaded files are held only while a report is built. Use a PRIVATE repository, set the app
  to private / restrict viewers, and add  APP_PASSWORD = "..."  in the app Secrets for a password prompt.
  Changes made inside the app (for example new wells added to wells_master.xlsx) are not saved on the
  server: download the updated wells_master.xlsx and replace the one in the repository.

DYNAMOMETER CARDS FOR RRL WELLS (optional) - new in 1.3
  Upload dyna screenshots (png / jpg) with the well name in the file name, e.g. BERENICE-08.png.
  A well with a new screenshot gets a "Dynamometer Card" page after its trend page. A well without a new
  one uses the last uploaded card (the caption says when it was uploaded and warns after 14 days, rule
  dyna_old_days). A well that never had a card is reported without the page. Files that do not match an RRL well
  are listed in the report observations and the check file.

TEAM STORAGE (so the whole team shares pump report history, dynacards and the wells list)
  Streamlit Cloud forgets files, so the app saves them in a SEPARATE private GitHub repository.
  1. GitHub: New repository, e.g. KPC-Reporting-data, set to Private, tick "Add a README file".
  2. GitHub > Settings > Developer settings > Personal access tokens > Fine-grained tokens > Generate new token:
     Repository access = Only select repositories -> KPC-Reporting-data;
     Permissions -> Repository permissions -> Contents = Read and write. Copy the token.
  3. Streamlit Cloud > your app > Manage app > Settings > Secrets, paste (with your own values):
         APP_PASSWORD = "choose a password"
         GITHUB_TOKEN = "github_pat_..."
         GITHUB_DATA_REPO = "your-user/KPC-Reporting-data"
  4. Save and reboot the app. The page now says "Team storage is ON".
  Pump reports are filed per well (data/pump_reports/<well>/<applicable date>_file.pdf): the newest applicable
  date is used and older ones stay as history. Without team storage the app still works, but nothing is
  remembered for the next run. On a PC (run.bat) everything is kept in the local "data" folder.
  Never commit the local "data" folder to the app repository (it is in .gitignore).

SETTINGS (settings folder - edit in Excel, no code needed)
  rules.xlsx, sheet "Rules": report title, report start date (blank = automatic), minimum stop length for
      ESP and RRL, amps / frequency / SPM thresholds, the well-test rule, comment thresholds.
  rules.xlsx, sheet "Overrides": one row per well to change a result by hand:
      Downtime %, Status note (e.g. "Under W/O"), Operating point, Extra comment (added to the well page).
      Example: NF wells always show 0% downtime; type a value here to change one.
  wells_master.xlsx: one row per well (the tool adds new wells automatically).
      "Test sheet name": fill in when a well is spelled differently in the test sheet
      (the check file suggests names under "Well test used").
      Nameplate amps and motor temperature limit give high-current / high-temperature comments.
      Pump data columns are kept for the pump-curve page (not used yet).

PUMP PAGE FOR ESP WELLS (new in 1.1)
  Put the ForeSite "ESP Analysis Report" PDFs (one per well) in  settings\pump_reports  (or in "input").
  The tool reads them automatically - nothing to type. For each ESP well that has a report, the well
  gets an extra page: pump / motor details, ESP analysis (design) vs this week, inflow/outflow chart,
  operating range chart and loading chart. If a well has several reports, the latest Applicable Date is used.
  Operating point: the last well-test liquid rate is placed on the pump range (scaled with the operating
  frequency): In range / Near Downthrust / Downthrust / Near Upthrust / Upthrust ("near" = within 10% of
  the range width from a limit, rule near_limit_pct). It also fills the Operating Point column.
  Priority: Overrides sheet, then this calculation, then a chat message.
  When to update: add a new PDF only when the ESP is re-analysed in ForeSite (pump change / workover,
  new frequency or design, new motor, changed fluid or reservoir conditions). A report older than
  180 days is flagged (rule pump_report_old_days).
  Head curve (optional): the PDF does not contain the pump head-capacity curve. To draw it, fill
  settings\pump_curves.xlsx (one row per catalogue curve point per stage, pump model written as in the report).
  Wells that have a pump report but no Foresite data are listed only if rule
  include_pump_wells_without_data is TRUE.
  Needs the library pypdf (installed by run.bat).

HOW DOWNTIME IS CALCULATED
  ESP: motor amps and frequency decide stopped / running. If both channels are dead (no usable
       readings) the tool uses PIP, motor temperature and vibration instead and marks the well
       LOW CONFIDENCE. If every channel reads zero all week the well is treated as stopped.
       Stops shorter than the minimum stop length are ignored.
  RRL: SPM at zero (idle cycle / stop), or max and min rod load both zero.
       Idle cycles count as downtime. Stops shorter than the minimum stop length are ignored.
  NF : always 0% (rule). Change it in the Overrides sheet when a well was down.
  Foresite logs a value only when it changes, so each channel is carried forward until its next
  reading. A long gap is not counted as downtime.
  Timestamps in the exports are treated as local time (they match the chat times).

KNOWN LIMITS (version 1)
  - The pump head curve needs the catalogue curve points (pump_curves.xlsx); without them the pump page
    shows the inflow/outflow, operating range and loading charts only.
  - The weekly pump-range check uses the last well-test rate; an old test gives an old answer (see check file).
  - Comments are drafts: always read them. Wells with no Foresite data show "No Foresite data".
  - Well test: the latest test on or before the end of the week is reported (rule can be changed).

IF SOMETHING GOES WRONG
  The window shows an error message. Send that message, plus the input files, for a fix.
