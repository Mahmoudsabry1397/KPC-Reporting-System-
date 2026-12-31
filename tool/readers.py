"""Readers: Foresite wide exports (csv / multi-sheet xlsx), well test sheet, WhatsApp chat."""
import re
import numpy as np
import pandas as pd
from .config import wkey

# canonical channel names -> substrings (lower case) found in the Foresite parameter names
CHANNELS = [
    ("amps", ["motor amp"]),
    ("freq", ["motor freq"]),
    ("pip", ["pump intake pressure"]),
    ("thp", ["tubing head pressure"]),
    ("csg", ["casing pressure"]),
    ("mtemp", ["motor temp"]),
    ("itemp", ["intake temp"]),
    ("vibz", ["vibration z"]),
    ("vib", ["vibration"]),
    ("tool", ["tool current"]),
    ("fpress", ["flowline pressure", "flow line pressure"]),
    ("ftemp", ["flow line temp", "line temp"]),
    ("fill", ["pump fillage"]),
    ("spm", ["spm"]),
    ("maxload", ["max load"]),
    ("minload", ["min load"]),
    ("dhp", ["down hole gauge pressure", "downhole gauge pressure"]),
    ("dht", ["down hole gauge temp", "downhole gauge temp"]),
]


def canon(param):
    p = str(param).lower().strip()
    for name, subs in CHANNELS:
        if any(s in p for s in subs):
            return name
    return None


def _clean_dates(col):
    t = pd.to_datetime(col, errors="coerce", utc=True)
    return t.dt.tz_localize(None)  # labelled UTC but is local wall-clock time (checked against the chat)


def _parse_wide(raw):
    """raw: DataFrame without header. Row 0 = well names (first column of each block), row 1 = parameters."""
    if raw.shape[0] < 3:
        return {}
    names = raw.iloc[0].tolist()
    cur = None
    well_of = {}
    for i in range(1, raw.shape[1]):
        v = names[i]
        if isinstance(v, str) and v.strip():
            cur = v.strip()
        well_of[i] = cur
    hdr = raw.iloc[1].tolist()
    body = raw.iloc[2:].reset_index(drop=True)
    t = _clean_dates(body[0])
    ok = t.notna()
    out = {}
    for i in range(1, raw.shape[1]):
        w = well_of.get(i)
        ch = canon(hdr[i])
        if not w or not ch:
            continue
        s = pd.to_numeric(body[i], errors="coerce")
        s.index = t
        s = s[ok.values]
        out.setdefault(w, {})
        if ch in out[w]:
            out[w][ch] = out[w][ch].combine_first(s)  # duplicated export columns: merge
        else:
            out[w][ch] = s
    res = {}
    for w, chans in out.items():
        df = pd.DataFrame(chans)
        df = df[~df.index.duplicated(keep="last")].sort_index()
        df = df.dropna(how="all")
        res[w] = df
    return res


def read_foresite(path):
    """Return {well: DataFrame(index=time, columns=channels)}. All sheets of a workbook are combined."""
    result = {}
    if str(path).lower().endswith((".xlsx", ".xlsm", ".xls")):
        sheets = pd.read_excel(path, sheet_name=None, header=None)
        parts = list(sheets.values())
    else:
        parts = [pd.read_csv(path, header=None, encoding="utf-8-sig", low_memory=False)]
    for raw in parts:
        for w, df in _parse_wide(raw).items():
            k = wkey(w)
            if k in result:
                result[k] = (w, result[k][1].combine_first(df))
            else:
                result[k] = (w, df)
    return {name: df for name, df in result.values()}


def _norm_col(c):
    return re.sub(r"\s+", " ", str(c).replace("\n", " ")).strip()


def read_tests(path):
    """Well test sheet: returns DataFrame with Date, Well, Key, Status, BOPD, BFPD, BSW, Gas, GOR, Remarks."""
    xl = pd.ExcelFile(path)
    sheet = None
    for s in xl.sheet_names:
        if s.strip().upper() == "TEST":
            sheet = s
    if sheet is None:
        for s in xl.sheet_names:
            if "TEST" in s.upper() and "SAMPLE" not in s.upper():
                sheet = s
                break
    if sheet is None:
        sheet = xl.sheet_names[0]
    raw = xl.parse(sheet, header=None)
    hdr_row = 0
    for i in range(min(10, len(raw))):
        vals = [_norm_col(v).lower() for v in raw.iloc[i].tolist()]
        if "date" in vals and "well name" in vals:
            hdr_row = i
            break
    cols = [_norm_col(v) for v in raw.iloc[hdr_row].tolist()]
    df = raw.iloc[hdr_row + 1:].copy()
    df.columns = cols
    df = df.loc[:, ~pd.Index(cols).duplicated(keep="first")]

    def pick(*cands):
        for c in df.columns:
            for k in cands:
                if c.lower() == k.lower() or c.lower().startswith(k.lower()):
                    return c
        return None

    c_date, c_well, c_stat = pick("Date"), pick("Well Name"), pick("Status")
    c_bopd, c_bfpd, c_bsw = pick("BOPD"), pick("BFPD"), pick("BS&W")
    c_gas, c_gor, c_rem = pick("Gas"), pick("GOR"), pick("Remarks")
    out = pd.DataFrame({
        "Date": pd.to_datetime(df[c_date], errors="coerce"),
        "Well": df[c_well].astype(str).str.replace("\n", " ", regex=False).str.strip(),
        "Key": df[c_well].map(wkey),
        "Status": df[c_stat].astype(str).str.split("\n").str[0].str.strip() if c_stat else "",
        "BOPD": pd.to_numeric(df[c_bopd], errors="coerce") if c_bopd else np.nan,
        "BFPD": pd.to_numeric(df[c_bfpd], errors="coerce") if c_bfpd else np.nan,
        "BSW": pd.to_numeric(df[c_bsw], errors="coerce") if c_bsw else np.nan,
        "Gas": df[c_gas] if c_gas else np.nan,
        "GOR": pd.to_numeric(df[c_gor], errors="coerce") if c_gor else np.nan,
        "Remarks": df[c_rem].astype(str) if c_rem else "",
    })
    out = out.dropna(subset=["Date"])
    out = out[out["Key"] != ""].sort_values("Date").reset_index(drop=True)
    return out


# ---------------------------------------------------------------- chat
_HDR = re.compile(r"^\[(\d{1,2}/\d{1,2}/\d{2,4}), (\d{1,2}:\d{2}(?::\d{2})?\s?[AP]M)\] ([^:\n]+?): ?(.*)$")
_MD_DATE = re.compile(r"^#{1,4}\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\s*$")
_MD_MSG = re.compile(r"^\[(\d{1,2}:\d{2}(?:\s?[AP]M)?)\]\s+\*\*(.+?)\*\*:\s*(.*)$", re.I)
_MD_MSG_ALT = re.compile(r"^\[(\d{1,2}:\d{2}(?:\s?[AP]M)?)\]\s+([^:]{1,80}):\s*(.*)$", re.I)
_TAG = re.compile(r"^\s*(.+?)\s*\|\s*([A-Za-z\.]+)\b(.*)$")


def _ts(d, t):
    t = t.replace("\u202f", " ").strip()
    for fmt in ("%m/%d/%y %I:%M:%S %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%y %I:%M %p", "%m/%d/%Y %I:%M %p"):
        try:
            return pd.to_datetime(f"{d} {t}", format=fmt)
        except ValueError:
            continue
    return pd.NaT


def _finish_chat_message(m, out):
    if not m or pd.isna(m.get("ts")):
        return
    lines = [re.sub(r"<(image|document|video|audio|sticker) omitted>", "", l).strip() for l in m["lines"]]
    lines = [l for l in lines if l]
    if not lines:
        return
    tag_wells, lift, body = [], "", lines
    mt = _TAG.match(lines[0].lstrip(">*_ `"))
    if mt and len(mt.group(1)) < 80 and mt.group(2).upper().replace(".", "") in ("ESP", "RRL", "SRP", "NF"):
        tag_wells = [w.strip(" *_`>") for w in re.split(r"&|,|\band\b", mt.group(1)) if w.strip()]
        lift = mt.group(2).upper().replace(".", "")
        body = lines[1:]
    obs, recs, in_rec = [], [], False
    for line in body:
        clean = line.lstrip(">*_-•· `").strip()
        if re.match(r"^recommend", clean, re.I):
            in_rec = True
            rest = clean.split(":", 1)[1].strip() if ":" in clean else ""
            if rest: recs.append(rest)
            continue
        (recs if in_rec else obs).append(clean)
    out.append({"ts": m["ts"], "sender": m["sender"], "text": "\n".join(lines),
                "tag_wells": tag_wells, "lift": lift, "obs": obs, "recs": recs})


def read_chat(path):
    """Read WhatsApp TXT exports and Markdown exports with date headings and [time] **sender:** lines."""
    txt = open(path, encoding="utf-8-sig", errors="ignore").read().replace("\u202f", " ").replace("\u200e", "")
    out, cur, current_date = [], None, None
    is_md = str(path).lower().endswith(".md") or bool(_MD_DATE.search(txt))
    for line in txt.splitlines():
        if is_md:
            dm = _MD_DATE.match(line.strip())
            if dm:
                if cur: _finish_chat_message(cur, out); cur = None
                current_date = pd.to_datetime(dm.group(1), format="%B %d, %Y", errors="coerce")
                continue
            mm = _MD_MSG.match(line) or _MD_MSG_ALT.match(line)
            if mm and not pd.isna(current_date):
                if cur: _finish_chat_message(cur, out)
                tm = mm.group(1).strip().upper()
                if re.fullmatch(r"\d{1,2}:\d{2}", tm):
                    tm += " AM"  # exports without AM/PM are treated as morning, matching the source export convention
                ts = pd.to_datetime(current_date.strftime("%m/%d/%Y") + " " + tm, format="%m/%d/%Y %I:%M %p", errors="coerce")
                cur = {"ts": ts, "sender": re.sub(r"[*_]", "", mm.group(2)).strip(), "lines": [mm.group(3)]}
            elif cur is not None:
                cur["lines"].append(line)
        else:
            m = _HDR.match(line)
            if m:
                if cur: _finish_chat_message(cur, out)
                cur = {"ts": _ts(m.group(1), m.group(2)), "sender": m.group(3).strip(), "lines": [m.group(4)]}
            elif re.match(r"^\[\d{1,2}/\d{1,2}/\d{2,4}, ", line):
                continue
            elif cur is not None:
                cur["lines"].append(line)
    if cur: _finish_chat_message(cur, out)
    return out


def extract_daily_status_events(messages):
    """Extract daily surveillance summary checkpoints; these are observations, not full-day intervals."""
    events = []
    for m in messages:
        text = m.get("text", "")
        if "Daily Surveillance Summary" not in text:
            continue
        period = re.search(r"\(([^)]+)\)\s*to\s*\(([^)]+)\)", text, re.I)
        stopped = re.search(r"Stopped Wells\s*\(\d+\)\s*:\s*(.*?)(?:\n[-=]{3,}|Miscommunication Wells|$)", text, re.I | re.S)
        running = re.search(r"Running\s*:\s*(\d+)", text, re.I)
        stopped_names = []
        if stopped:
            stopped_names = [x.strip(" -*\t\r\n") for x in re.split(r",|\n", stopped.group(1)) if x.strip(" -*\t\r\n")]
        events.append({"Timestamp": m["ts"], "Period": (period.group(1) + " to " + period.group(2)) if period else "",
                       "Running count": int(running.group(1)) if running else None,
                       "Stopped wells": ", ".join(stopped_names),
                       "Evidence type": "Daily status checkpoint (not a continuous shutdown interval)"})
    return events

