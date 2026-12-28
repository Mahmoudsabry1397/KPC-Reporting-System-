"""Pump data: ForeSite 'ESP Analysis Report' PDFs, optional pump curves, operating-range assessment."""
import os
import re
import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from .config import wkey, num, _style_header

CURVE_COLS = ["Pump model", "Ref frequency (Hz)", "Rate (bpd)", "Head per stage (ft)", "Power per stage (hp)"]


# ------------------------------------------------------------------ PDF reading
def pdf_text(path):
    from pypdf import PdfReader  # imported here so the tool still runs without pypdf when there are no PDFs
    r = PdfReader(path)
    out = []
    for p in r.pages:
        try:
            out.append(p.extract_text(extraction_mode="layout"))
        except TypeError:  # old pypdf without layout mode
            out.append(p.extract_text())
    return "\n".join(out)


def _n(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return None


def _val(text, label, flags=re.I):
    m = re.search(label + r"\s+([-+]?[\d,]*\.?\d+)", text, flags)
    return _n(m.group(1)) if m else None


def _date(text, label):
    m = re.search(label + r"\s+(\d{1,2}/\d{1,2}/\d{4})", text, re.I)
    return pd.to_datetime(m.group(1), format="%m/%d/%Y", errors="coerce") if m else pd.NaT


def parse_report(text):
    """Parse the text of a ForeSite ESP analysis report. Returns dict or None."""
    m = re.search(r"ForeSite Well\s+(\S+)", text, re.I)
    if not m:
        return None
    d = {"well": m.group(1).strip(), "applicable": _date(text, r"Applicable Date"),
         "analysis_date": _date(text, r"Analysis Date")}
    for line in text.splitlines():
        p = re.search(r"^\s*([A-Za-z]+)\s+(.+?)\s+(\d{1,4})\s+([\d,]+\.\d)\s+([\d,]+\.\d)(?:\s|$)", line)
        if p and "pump_model" not in d:
            d.update(pump_mfr=p.group(1), pump_model=p.group(2).strip(), stages=int(p.group(3)),
                     qmin=_n(p.group(4)), qmax=_n(p.group(5)))
        q = re.search(r"^\s*(\S+)\s+(.+?)\s+([\d\.]+)\s*hp,\s*([\d,\.]+)\s*V,\s*([\d\.]+)\s*A\s+([\d\.]+)\s*hp,\s*([\d,\.]+)\s*V,\s*([\d\.]+)\s*A", line)
        if q and "motor_model" not in d:
            d.update(motor_mfr=q.group(1), motor_model=q.group(2).strip(), np_hp=_n(q.group(3)), np_v=_n(q.group(4)),
                     np_a=_n(q.group(5)), op_hp=_n(q.group(6)), op_v=_n(q.group(7)), op_a=_n(q.group(8)))
    d["head_tuning"] = _val(text, r"Head Tuning Factor")
    d["wear"] = _val(text, r"Motor Wear Factor")
    d["freq"] = _val(text, r"Operating ESP Frequency") or _val(text, r"Operating Frequency")
    d["rate"] = _val(text, r"Operating Rate")
    d["pip"] = _val(text, r"Pressure at Pump Intake") or _val(text, r"Operating Pressure")
    d["pdp"] = _val(text, r"Pressure at Pump Discharge")
    d["temp"] = _val(text, r"Operating Temperature")
    d["mtemp"] = _val(text, r"Motor Temperature")
    d["power"] = _val(text, r"Operating ESP Power")
    d["tdh"] = _val(text, r"Total Dynamic Head")
    d["fluid_level"] = _val(text, r"Fluid Level(?! above)")
    d["fluid_above"] = _val(text, r"Fluid Level above Pump")
    d["free_gas"] = _val(text, r"% Free Gas Pump Intake")
    d["motor_load"] = _val(text, r"Motor Load")
    d["shaft_load"] = _val(text, r"Shaft Load")
    d["thrust"] = _val(text, r"Thrust \(for floater pump only\)")
    d["max_hz_motor"] = _val(text, r"Motor HP \(100% load\)")
    d["max_hz_shaft"] = _val(text, r"Shaft Strength \(100% load\)")
    d["max_hz_intake"] = _val(text, r"Min\. Intake Pressure \([^)]*\)")
    st = re.search(r"ESP Operating Conditions\s+([A-Za-z ]+?)\s*(?:\n|$)", text)
    d["status"] = st.group(1).strip() if st else ""
    lay = re.search(r"Layer\s+\d+\s+" + r"\s+".join([r"([\d,\.]+)"] * 7), text)
    if lay:
        v = [_n(x) for x in lay.groups()]
        d.update(res_pressure=v[0], layer_liq=v[1], layer_wc=v[4], layer_oil=v[5])
    rows = []
    for line in text.splitlines():
        g = re.match(r"^\s*([\d,]+\.\d)\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)\s*$", line)
        if g:
            rows.append([_n(x) for x in g.groups()])
    d["io"] = pd.DataFrame(rows, columns=["rate", "inflow", "outflow", "power"]) if rows else None
    if d.get("rate") and d.get("res_pressure") and d.get("pip") and d["res_pressure"] > d["pip"]:
        d["pi"] = d["rate"] / (d["res_pressure"] - d["pip"])
    need = ("pump_model", "stages", "qmin", "qmax", "freq")
    if any(d.get(k) in (None, "") for k in need):
        d["incomplete"] = True
    return d


def archive_pump_pdf(path, data_dir, log=print):
    """Copy an uploaded ESP analysis PDF into data/pump_reports/<WELL>/ (history is kept, nothing is overwritten)."""
    import shutil
    try:
        d = parse_report(pdf_text(path))
    except ImportError:
        log("  PDF reports found but the 'pypdf' library is missing: run  pip install pypdf")
        return None
    except Exception as e:  # noqa
        log(f"  Could not read {os.path.basename(path)}: {e}")
        return None
    if not d:
        log(f"  {os.path.basename(path)}: not a ForeSite ESP analysis report - skipped")
        return None
    dest_dir = os.path.join(data_dir, "pump_reports", wkey(d["well"]))
    os.makedirs(dest_dir, exist_ok=True)
    stamp = d["applicable"].strftime("%Y-%m-%d") if not pd.isna(d["applicable"]) else "undated"
    dest = os.path.join(dest_dir, f"{stamp}_{os.path.basename(path)}")
    if not os.path.exists(dest):
        shutil.copyfile(path, dest)
        log(f"  Pump report saved for {d['well']} (applicable {stamp})")
    return dest


def read_pump_reports(folders, log=print):
    """All ForeSite ESP analysis PDFs in the folders (sub-folders included). Latest 'Applicable Date' per well wins;
    older reports stay on disk as history."""
    recs = {}
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        found = []
        for root, _, names in os.walk(folder):
            found += [os.path.join(root, n) for n in sorted(names)]
        for path in found:
            f = os.path.basename(path)
            if not f.lower().endswith(".pdf") or f.startswith("_"):
                continue
            try:
                d = parse_report(pdf_text(path))
            except ImportError:
                log("  PDF reports found but the 'pypdf' library is missing: run  pip install pypdf")
                return recs
            except Exception as e:  # noqa
                log(f"  Could not read {f}: {e}")
                continue
            if not d:
                continue  # not a ForeSite ESP analysis report (e.g. another PDF)
            d["file"] = f
            if d.get("incomplete"):
                log(f"  {f}: some fields were not found (pump range / frequency) - check the layout")
            k = wkey(d["well"])
            old = recs.get(k)
            if old is None or (d["applicable"], d["analysis_date"]) >= (old["applicable"], old["analysis_date"]):
                recs[k] = d
    return recs


# ------------------------------------------------------------------ pump curves (optional)
def ensure_curves(path):
    if os.path.exists(path):
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Curves"
    ws.append(CURVE_COLS)
    _style_header(ws, len(CURVE_COLS))
    ws.append(["(example) WE-1500 AR COMP", 60, 500, 30.0, 0.3])
    ws.append(["(rows starting with '(' are ignored. One row per point of the catalogue curve, per stage.)",
               None, None, None, None])
    for col, w in zip("ABCDE", (30, 18, 14, 20, 20)):
        ws.column_dimensions[col].width = w
    wb.save(path)


def read_curves(path):
    ensure_curves(path)
    df = pd.read_excel(path, sheet_name="Curves")
    df = df[df.iloc[:, 0].notna() & ~df.iloc[:, 0].astype(str).str.startswith("(")]
    out = {}
    for model, g in df.groupby(df.columns[0]):
        g = g.apply(pd.to_numeric, errors="coerce") if False else g
        pts = pd.DataFrame({"fref": pd.to_numeric(g.iloc[:, 1], errors="coerce"),
                            "q": pd.to_numeric(g.iloc[:, 2], errors="coerce"),
                            "h": pd.to_numeric(g.iloc[:, 3], errors="coerce")}).dropna().sort_values("q")
        if len(pts) >= 3:
            out[wkey(model)] = pts
    return out


def head_curve(curve, stages, tuning, f, qs):
    """Total head (ft) at the rates qs for operating frequency f (affinity laws), head tuning applied."""
    fref = float(curve["fref"].iloc[0])
    q_ref = np.asarray(qs, float) * fref / f
    h = np.interp(q_ref, curve["q"].values, curve["h"].values, left=np.nan, right=np.nan)
    return h * stages * (f / fref) ** 2 * (tuning or 1.0)


# ------------------------------------------------------------------ assessment
def assess(rec, weekly, rules):
    """Place this week's liquid rate on the pump operating range (scaled with frequency)."""
    fd = rec["freq"]
    f = weekly.get("freq") or fd
    scale = f / fd if fd else 1.0
    qmin, qmax = rec["qmin"] * scale, rec["qmax"] * scale
    q = weekly.get("rate")
    near = num(rules.get("near_limit_pct"), 10) / 100.0
    a = {"f": f, "scale": scale, "qmin": qmin, "qmax": qmax, "q": q, "pos_pct": None, "cls": None}
    if q is not None and not pd.isna(q) and qmax > qmin:
        w = qmax - qmin
        a["pos_pct"] = (q - qmin) / w * 100
        if q < qmin:
            a["cls"] = "Downthrust"
        elif q < qmin + near * w:
            a["cls"] = "Near Downthrust"
        elif q > qmax:
            a["cls"] = "Upthrust"
        elif q > qmax - near * w:
            a["cls"] = "Near Upthrust"
        else:
            a["cls"] = "In range"
    amps = weekly.get("amps")
    a["motor_load"] = amps / rec["np_a"] * 100 if amps and rec.get("np_a") else None
    return a


def pump_bullets(rec, a, weekly):
    b = []
    if a["cls"]:
        b.append(f"Liquid rate {a['q']:.0f} bpd is {a['pos_pct']:.0f}% of the pump operating range "
                 f"({a['qmin']:.0f}-{a['qmax']:.0f} bpd at {a['f']:.0f} Hz): {a['cls']}.")
    if a["motor_load"]:
        b.append(f"Motor load about {a['motor_load']:.0f}% of nameplate current"
                 + (f" (ESP analysis: {rec['motor_load']:.0f}%)." if rec.get("motor_load") else "."))
    if abs(a["f"] - rec["freq"]) >= 0.5:
        b.append(f"Operating frequency {a['f']:.0f} Hz differs from the ESP analysis ({rec['freq']:.0f} Hz).")
    return b


def design_rows(rec, a, weekly, test):
    """Rows (parameter, ESP analysis, this week, comment) for the pump page."""
    def f0(v, d=0):
        return "-" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:,.{d}f}"
    rows = [
        ["Liquid rate (bpd)", f0(rec.get("rate")), f0(a["q"]) if a["q"] is not None else "-",
         (a["cls"] or "") + (f" ({a['pos_pct']:.0f}% of range)" if a["pos_pct"] is not None else "")],
        ["Water cut (%)", f0(rec.get("layer_wc"), 0), f0(weekly.get("bsw")) if weekly.get("bsw") is not None else "-", ""],
        ["Frequency (Hz)", f0(rec.get("freq"), 1), f0(weekly.get("freq"), 1), ""],
        ["Motor load (% of nameplate)", f0(rec.get("motor_load"), 0), f0(a["motor_load"], 0), ""],
        ["Pump intake pressure", f0(rec.get("pip")) + " psia",
         f0(weekly.get("pip")) + (" psi" if weekly.get("pip") is not None else ""),
         "weekly = median of Foresite PIP" if weekly.get("pip") is not None else ""],
        ["Motor temperature (F)", f0(rec.get("mtemp"), 0), f0(weekly.get("mtemp"), 0), ""],
    ]
    return rows


def equipment_rows(rec):
    """Equipment details only (no design results)."""
    def f0(v, d=0, unit=""):
        return "-" if v is None else f"{v:,.{d}f}{unit}"
    app = rec.get("applicable")
    return [
        ["Pump", f"{rec.get('pump_mfr', '')} {rec.get('pump_model', '')}".strip(), "Motor",
         f"{rec.get('motor_mfr', '')} {rec.get('motor_model', '')}".strip()],
        ["Stages", f0(rec.get("stages")), "Nameplate", f"{f0(rec.get('np_hp'))} hp, {f0(rec.get('np_v'))} V, {f0(rec.get('np_a'))} A"],
        ["Operating range (at analysis Hz)", f"{f0(rec.get('qmin'))} - {f0(rec.get('qmax'))} bpd",
         "Max Hz (motor HP / shaft / intake)",
         f"{f0(rec.get('max_hz_motor'), 1)} / {f0(rec.get('max_hz_shaft'), 1)} / {f0(rec.get('max_hz_intake'), 1)}"],
        ["Head tuning factor", f0(rec.get("head_tuning"), 4), "ESP analysis date",
         "-" if app is None or pd.isna(app) else f"{app:%d-%b-%Y}"],
    ]
