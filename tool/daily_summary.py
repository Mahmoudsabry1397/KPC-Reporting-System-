"""Import the structured Daily Surveillance Summary workbook.

The workbook is an evidence source, not OCR: it must contain a `Raw stopped windows`
sheet with Well/From/To columns. Adjacent daily windows for the same well are merged.
Rows are applied only when their timestamps are valid and within the report period.
"""
from __future__ import annotations
import pandas as pd
from .config import wkey


def _dt(value):
    x = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(x) else pd.Timestamp(x)


def load_daily_events(path, t0, t1):
    xls = pd.ExcelFile(path)
    sheet = next((s for s in ("Raw stopped windows", "Shutdown Events", "Shutdown events") if s in xls.sheet_names), None)
    if sheet is None:
        raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df = pd.read_excel(path, sheet_name=sheet)
    cols = {str(c).strip().lower(): c for c in df.columns}
    def find(*names):
        return next((cols[n] for n in names if n in cols), None)
    wc, fc, tc = find("well", "well name"), find("from", "start", "stop"), find("to", "end", "restart")
    if not all((wc, fc, tc)):
        raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows = []
    for _, row in df.iterrows():
        well, a, b = str(row[wc]).strip(), _dt(row[fc]), _dt(row[tc])
        if not well or well.lower() == "nan" or a is None or b is None or b <= a:
            continue
        a, b = max(a, t0), min(b, t1)
        if b > a:
            rows.append({"well": well, "key": wkey(well), "start": a, "end": b,
                         "source": str(row.get(find("source"), "Daily Surveillance Summary") or "Daily Surveillance Summary"),
                         "evidence": str(row.get(find("evidence"), "Daily stopped/shutdown window") or "Daily stopped/shutdown window")})
    rows.sort(key=lambda z: (z["key"], z["start"]))
    merged = []
    for e in rows:
        if merged and merged[-1]["key"] == e["key"] and e["start"] <= merged[-1]["end"]:
            merged[-1]["end"] = max(merged[-1]["end"], e["end"])
            merged[-1]["evidence"] = "Adjacent/overlapping daily stopped windows merged; boundaries follow daily reports"
        else:
            merged.append(dict(e))
    return merged


def apply_daily_events(path, results, t0, t1):
    events = load_daily_events(path, t0, t1)
    explicit_review = set()
    try:
        xls = pd.ExcelFile(path)
        if "Weekly overview check" in xls.sheet_names:
            chk = pd.read_excel(path, sheet_name="Weekly overview check")
            if "Well" in chk.columns and "Review" in chk.columns:
                for _, row in chk.iterrows():
                    review = str(row.get("Review", "")).lower()
                    if any(word in review for word in ("conflict", "verify", "reconcile", "review")):
                        explicit_review.add(wkey(row.get("Well")))
    except Exception:
        pass
    by_key = {}
    for e in events:
        by_key.setdefault(e["key"], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    result_keys = {r["key"] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            why = ("Daily Summary workbook explicitly flags this well for reconciliation; manual review required."
                   if key in explicit_review else
                   "Well appears in Daily Summary but is absent from the current ForeSite master list; verify lift group / input exports before adding it.")
            conflicts.append({"well": items[0]["well"], "daily_pct": sum((e["end"]-e["start"]).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              "foresite_pct": None, "review": why})
    for r in results:
        items = by_key.get(r["key"], [])
        if not items:
            continue
        # Daily windows are authoritative only for the intervals explicitly listed.
        daily_min = sum((e["end"] - e["start"]).total_seconds() / 60 for e in items)
        daily_pct = daily_min / ((t1 - t0).total_seconds() / 60) * 100
        # The Daily Surveillance Summary is the user's designated source of truth.
        # Only an explicit reconciliation flag in the workbook blocks application.
        conflict = r["key"] in explicit_review
        if conflict:
            conflicts.append({"well": r["well"], "daily_pct": daily_pct,
                              "foresite_pct": float(r.get("calc_down_pct", 0)),
                              "review": "Daily Summary workbook explicitly flags this well for reconciliation; manual review required."})
            continue
        r["events"] = [{"start": e["start"], "end": e["end"],
                        "dur_min": (e["end"] - e["start"]).total_seconds() / 60,
                        "source": "Daily Surveillance Summary", "evidence": e["evidence"]} for e in items]
        r["down_min"] = daily_min
        r["down_h"] = daily_min / 60
        r["down_pct"] = daily_pct
        # Daily evidence resolves overlapping unknown telemetry intervals as stopped.
        r["unknown_h"] = max(0.0, float(r.get("unknown_h", 0)) - r["down_h"])
        r["uptime_h"] = max(0.0, total_h - r["down_h"] - r["unknown_h"])
        r["state_end"] = "Stopped" if items[-1]["end"] >= t1 else r.get("state_end", "Unknown")
        r["mode"] = "Daily Surveillance Summary (merged stopped windows)"
        r["notes"] = list(r.get("notes", [])) + ["Downtime uses explicit Daily Surveillance Summary windows; adjacent daily entries were merged."]
        applied.extend({"Well": r["well"], "From": e["start"], "To": e["end"],
                        "Duration (h)": round((e["end"] - e["start"]).total_seconds() / 3600, 3),
                        "Evidence": e["evidence"]} for e in items)
    return applied, conflicts
