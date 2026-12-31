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
_TAG = re.compile(r"^\s*(.+?)\s*\|\s*([A-Za-z\.]+)\b(.*)$")


def _ts(d, t):
    t = t.replace("\u202f", " ").strip()
    for fmt in ("%m/%d/%y %I:%M:%S %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%y %I:%M %p", "%m/%d/%Y %I:%M %p"):
        try:
            return pd.to_datetime(f"{d} {t}", format=fmt)
        except ValueError:
            continue
    return pd.NaT


def read_chat(path):
    """Read WhatsApp TXT exports and Markdown chat extracts.

    Supports standard WhatsApp [MM/DD/YY, time] Sender: message exports and
    Markdown exports with date headings (## December 21, 2026) followed by
    [1:39 AM] **Sender:** message blocks. Message timestamps are retained for
    engineering context only; downtime intervals must come from daily reports.
    """
    txt = open(path, encoding="utf-8", errors="ignore").read().replace("\u202f", " ").replace("\u200e", "")
    msgs, cur, current_day = [], None, None
    md_header = re.compile(r"^\s*\[(\d{1,2}:\d{2}(?::\d{2})?\s*[AP]M)\]\s*(?:\*\*|__)(.*?)(?:\*\*|__)\s*:?[ \t]*(.*)$", re.I)
    date_heading = re.compile(r"^\s*#{1,6}\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\s*$")
    for line in txt.splitlines():
        dh = date_heading.match(line)
        if dh:
            if cur:
                msgs.append(cur); cur = None
            current_day = pd.to_datetime(dh.group(1), errors="coerce")
            continue
        m = _HDR.match(line)
        if m:
            if cur:
                msgs.append(cur)
            cur = {"ts": _ts(m.group(1), m.group(2)), "sender": m.group(3).strip(), "lines": [m.group(4)]}
            continue
        mm = md_header.match(line)
        if mm and current_day is not None and not pd.isna(current_day):
            if cur:
                msgs.append(cur)
            tm = mm.group(1).strip()
            ts = pd.to_datetime(f"{current_day.strftime('%Y-%m-%d')} {tm}", errors="coerce")
            sender = re.sub(r"\s+", " ", mm.group(2)).strip().rstrip(":")
            first = mm.group(3).strip()
            cur = {"ts": ts, "sender": sender, "lines": [first] if first else []}
            continue
        if re.match(r"^\[\d{1,2}/\d{1,2}/\d{2,4}, ", line):
            continue  # WhatsApp system notification
        if cur is not None:
            # Markdown quote markers are presentation, not message content.
            cur["lines"].append(re.sub(r"^\s*>\s?", "", line))
    if cur:
        msgs.append(cur)

    out = []
    for m in msgs:
        if pd.isna(m["ts"]):
            continue
        lines = [re.sub(r"<(image|document|video|audio|sticker) omitted>", "", l).strip()
                 for l in m["lines"]]
        lines = [re.sub(r"^_+|_+$", "", l).strip() for l in lines if l.strip()]
        if not lines:
            continue
        tag_wells, lift, body = [], "", lines
        mt = _TAG.match(lines[0])
        if mt and len(mt.group(1)) < 80 and mt.group(2).upper().replace(".", "") in ("ESP", "RRL", "SRP", "NF"):
            tag_wells = [w.strip() for w in re.split(r"&|,|\band\b", mt.group(1)) if w.strip()]
            lift = mt.group(2).upper().replace(".", "")
            body = lines[1:]
        obs, recs, in_rec = [], [], False
        for l in body:
            clean = l.lstrip("*-•· ").strip()
            if not clean:
                continue
            if re.match(r"^recommend", clean, re.I):
                in_rec = True
                rest = clean.split(":", 1)[1].strip() if ":" in clean else ""
                if rest:
                    recs.append(rest)
                continue
            (recs if in_rec else obs).append(clean)
        out.append({"ts": m["ts"], "sender": m["sender"], "text": "\n".join(lines),
                    "tag_wells": tag_wells, "lift": lift, "obs": obs, "recs": recs})
    return out

