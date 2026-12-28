"""Settings: rules.xlsx (Rules + Overrides sheets) and wells_master.xlsx."""
import os
import re
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment

HDR_FILL = PatternFill("solid", fgColor="1F5F7F")
HDR_FONT = Font(bold=True, color="FFFFFF")

DEFAULT_RULES = [
    ("report_title", "Weekly Report", "Title on the cover page."),
    ("report_prefix", "KPC_Weekly_Report", "Start of the output file name."),
    ("prepared_by", "WFD Digital Solutions Team", "Shown on the cover page."),
    ("report_start", "", "First day of the report week (YYYY-MM-DD). Leave blank to detect it from the data."),
    ("report_days", 7, "Length of the report period in days."),
    ("esp_min_stop_min", 5, "ESP: a stop shorter than this (minutes) is ignored (data glitch / short trip)."),
    ("rrl_min_stop_min", 10, "RRL: an idle/stop shorter than this (minutes) is ignored."),
    ("esp_amps_run_min", 2, "ESP: motor amps at or below this value mean the motor is stopped."),
    ("esp_freq_run_min", 1, "ESP: motor frequency (Hz) at or below this value means the motor is stopped."),
    ("rrl_spm_run_min", 0.5, "RRL: SPM at or below this value means the unit is stopped / idle."),
    ("nf_downtime_zero", True, "NF wells: downtime is always 0% (edit manually in the Overrides sheet when needed)."),
    ("test_rule", "latest_on_or_before_end", "Which well test is reported: latest_on_or_before_end or latest_in_week."),
    ("old_test_days", 30, "Flag a well test older than this many days (check file only)."),
    ("pip_change_flag_psi", 15, "Weekly PIP change (psi) that is written into the comments."),
    ("amps_fluct_pct", 4, "Motor amps variation (%) above which amps are described as fluctuating."),
    ("press_fluct_pct", 5, "Pressure variation (%) above which WHP/pressure is described as fluctuating."),
    ("near_limit_pct", 10, "Pump range: within this % of the range width from a limit is 'Near Downthrust / Upthrust'."),
    ("pump_report_old_days", 180, "Flag a ForeSite ESP analysis report older than this many days."),
    ("include_pump_wells_without_data", False, "Add ESP wells that have a pump report but no Foresite data to the report."),
    ("dyna_old_days", 14, "Dynamometer card: caption warns when the last uploaded card is older than this many days."),
    ("include_chat_comments", True, "Add field observations and recommendations from the chat to each well page."),
]

OVR_COLS = ["Well", "Downtime %", "Status note", "Operating point", "Extra comment"]
MASTER_COLS = ["Well", "Lift", "Test sheet name", "Nameplate amps", "Motor temp limit (F)", "Pump type", "Stages",
               "Setting depth (ft)", "ROR min (bpd)", "ROR max (bpd)", "Notes"]


def wkey(name):
    """Normalise a well name so 'Berenice 38', 'BERENICE-38' and 'berenice-38' match."""
    if name is None:
        return ""
    s = str(name).split("\n")[0]
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _style_header(ws, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill, cell.font = HDR_FILL, HDR_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def _to_value(v):
    if isinstance(v, str):
        t = v.strip()
        if t.upper() == "TRUE":
            return True
        if t.upper() == "FALSE":
            return False
        try:
            return float(t) if "." in t else int(t)
        except ValueError:
            return t
    return v


def ensure_rules(path):
    if os.path.exists(path):
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Rules"
    ws.append(["Key", "Value", "Description"])
    for row in DEFAULT_RULES:
        ws.append(list(row))
    _style_header(ws, 3)
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 100
    wo = wb.create_sheet("Overrides")
    wo.append(OVR_COLS)
    _style_header(wo, len(OVR_COLS))
    wo.append(["(example) NU-17", "", "Under W/O", "", ""])
    for col, w in zip("ABCDE", (22, 14, 26, 22, 70)):
        wo.column_dimensions[col].width = w
    wb.save(path)


def load_rules(path):
    ensure_rules(path)
    rules = {k: v for k, v, _ in DEFAULT_RULES}
    wb = load_workbook(path, data_only=True)
    ws = wb["Rules"]
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row and row[0]:
            val = _to_value(row[1]) if row[1] is not None else ""
            rules[str(row[0]).strip()] = val
    overrides = {}
    if "Overrides" in wb.sheetnames:
        for row in wb["Overrides"].iter_rows(min_row=2, values_only=True):
            if not row or not row[0] or str(row[0]).startswith("("):
                continue
            d = dict(zip(OVR_COLS, row))
            overrides[wkey(d["Well"])] = d
    return rules, overrides


def load_master(path, wells):
    """wells: dict well -> lift. Creates / extends wells_master.xlsx, returns dict key -> row."""
    rows = {}
    if os.path.exists(path):
        wb = load_workbook(path, data_only=True)
        ws = wb.active
        hdr = [c.value for c in ws[1]]
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r and r[0]:
                rows[wkey(r[0])] = dict(zip(hdr, r))
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Wells"
        ws.append(MASTER_COLS)
        _style_header(ws, len(MASTER_COLS))
        for col, w in zip("ABCDEFGHIJK", (22, 8, 24, 16, 18, 18, 10, 16, 14, 14, 50)):
            ws.column_dimensions[col].width = w
    ws = wb.active
    changed = False
    for well, lift in wells.items():
        if wkey(well) not in rows:
            hdr = [c.value for c in ws[1]]
            vals = [well, lift] + [None] * (len(hdr) - 2)
            ws.append(vals)
            rows[wkey(well)] = dict(zip(hdr, vals))
            changed = True
    if changed or not os.path.exists(path):
        wb.save(path)
    return rows


def num(v, default=None):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default
