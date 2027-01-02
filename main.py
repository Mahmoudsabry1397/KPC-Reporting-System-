"""Weekly report tool - run with run.bat (or: python main.py).

Put the week's files in the 'input' folder:
  * Foresite exports (csv or xlsx, any number of sheets): file name contains ESP, RRL or NF
  * well test sheet (xlsx): file name contains TEST
  * WhatsApp chat export (txt)
Outputs go to the 'output' folder: the Word report and a check file (Excel).
"""
import os
import re
import shutil
import sys
import traceback
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from tool.config import load_rules, load_master, wkey, num  # noqa: E402
from tool.readers import read_foresite, read_tests, read_chat  # noqa: E402
from tool import analysis as an  # noqa: E402
from tool import charts as ch  # noqa: E402
from tool import pump as pp  # noqa: E402
from tool import dyna as dy  # noqa: E402
from tool.report import build_report  # noqa: E402
from tool.performance_workbook import build_performance_workbook  # noqa: E402
from tool.daily_summary import apply_daily_events, apply_md_events, load_latest_md_quality_issues  # noqa: E402
from tool.evidence_engine import build_evidence  # noqa: E402

INPUT = os.path.join(BASE, "input")
OUTPUT = os.path.join(BASE, "output")
SETTINGS = os.path.join(BASE, "settings")
ASSETS = os.path.join(SETTINGS, "assets")


def classify(fname):
    stem = os.path.splitext(fname)[0].upper()
    ext = os.path.splitext(fname)[1].lower()
    if ext in (".txt", ".md", ".markdown"):
        return "chat"
    if stem.startswith("DAILY__") and ext in (".xlsx", ".xlsm"):
        return "daily"
    for tag, kind in (("ESP__", "ESP"), ("RRL__", "RRL"), ("NF__", "NF"), ("TEST__", "test")):
        if stem.startswith(tag) and ext in (".csv", ".xlsx", ".xlsm", ".xls"):
            return kind  # explicit prefix added by the web app
    if ext in (".png", ".jpg", ".jpeg"):
        return "dyna"
    if ext == ".pdf":
        return "pdf"
    if ext not in (".csv", ".xlsx", ".xlsm", ".xls"):
        return None
    if "TEST" in stem:
        return "test"
    if re.search(r"(^|[^A-Z])ESP", stem):
        return "ESP"
    if re.search(r"RRL|SRP", stem):
        return "RRL"
    if re.search(r"(^|[^A-Z])NF", stem):
        return "NF"
    return None


LOG = print


def log(msg):
    LOG(msg)



def professional_comment(value):
    """Light editorial cleanup without changing the technical meaning."""
    text = re.sub(r"\\s+", " ", str(value or "")).strip(" -*•")
    if not text:
        return ""
    text = re.sub(r"^(observation|comment|remark)\\s*:\\s*", "", text, flags=re.I)
    text = text[0].upper() + text[1:]
    if text[-1] not in ".!?":
        text += "."
    return text


def short(d):
    return d.strftime("%d-%b")


def main(input_dir=None, output_dir=None, settings_dir=None, log_fn=None, data_dir=None):
    """Run the tool. Folders default to input / output / settings next to this file.
    Returns (word_report_path, check_file_path), or None when there was nothing to do."""
    global INPUT, OUTPUT, SETTINGS, ASSETS, LOG, DATA
    INPUT = input_dir or os.path.join(BASE, "input")
    OUTPUT = output_dir or os.path.join(BASE, "output")
    SETTINGS = settings_dir or os.path.join(BASE, "settings")
    ASSETS = os.path.join(SETTINGS, "assets")
    DATA = data_dir or os.path.join(BASE, "data")  # kept between runs: pump report history, dynacards, wells master
    os.makedirs(DATA, exist_ok=True)
    LOG = log_fn or (lambda m: print(m, flush=True))
    os.makedirs(OUTPUT, exist_ok=True)
    tmp = os.path.join(OUTPUT, "_charts")
    os.makedirs(tmp, exist_ok=True)
    rules, overrides = load_rules(os.path.join(SETTINGS, "rules.xlsx"))

    files = {"ESP": [], "RRL": [], "NF": [], "test": [], "chat": [], "dyna": [], "pdf": [], "daily": []}
    for f in sorted(os.listdir(INPUT)):
        if f.startswith("~$") or f.startswith("_"):
            continue
        k = classify(f)
        if k:
            files[k].append(os.path.join(INPUT, f))
        elif os.path.isfile(os.path.join(INPUT, f)):
            log(f"  (skipped unknown file: {f})")
    log("Input files found: " + ", ".join(f"{k}={len(v)}" for k, v in files.items()))

    wells = {}  # lift -> {well: df}
    for lift in ("ESP", "RRL", "NF"):
        wells[lift] = {}
        for p in files[lift]:
            log(f"Reading {lift} data: {os.path.basename(p)}")
            for w, df in read_foresite(p).items():
                wells[lift][w] = df if w not in wells[lift] else wells[lift][w].combine_first(df)
    all_dfs = [df for lift in wells.values() for df in lift.values()]
    if not all_dfs:
        log("No Foresite data found in the input files.")
        return None
    t0, t1 = an.report_window(all_dfs, rules)
    period = f"{t0.day} {t0.strftime('%b')} to {(t1 - pd.Timedelta(days=1)).day} " \
             f"{(t1 - pd.Timedelta(days=1)).strftime('%b %Y')}"
    log(f"Report period: {period}")

    os.makedirs(os.path.join(SETTINGS, "pump_reports"), exist_ok=True)
    for pdf in files["pdf"]:
        pp.archive_pump_pdf(pdf, DATA, log)
    pump_recs = pp.read_pump_reports([os.path.join(SETTINGS, "pump_reports"), os.path.join(DATA, "pump_reports")], log)
    curves = pp.read_curves(os.path.join(SETTINGS, "pump_curves.xlsx"))
    log(f"ESP analysis (pump) reports: {len(pump_recs)}   pump curves: {len(curves)}")
    if rules.get("include_pump_wells_without_data"):
        have = {wkey(w) for lift in wells.values() for w in lift}
        for rec in pump_recs.values():
            if wkey(rec["well"]) not in have:
                wells["ESP"][rec["well"]] = pd.DataFrame()

    tests = read_tests(files["test"][0]) if files["test"] else None
    if tests is not None:
        log(f"Well test sheet: {len(tests)} tests read")
    chat = []
    whatsapp_chat = []
    for chat_path in files["chat"]:
        parsed = read_chat(chat_path)
        chat.extend(parsed)
        if os.path.splitext(chat_path)[1].lower() == ".txt":
            whatsapp_chat.extend(parsed)
        log(f"Weekly chat export: {os.path.basename(chat_path)} ({len(parsed)} messages)")
    historical_paths = [os.path.join(DATA, "chat_history", "master" + ext) for ext in (".txt", ".md")]
    for historical_chat in historical_paths:
        if os.path.exists(historical_chat):
            parsed = read_chat(historical_chat)
            chat.extend(parsed)
            if os.path.splitext(historical_chat)[1].lower() == ".txt":
                whatsapp_chat.extend(parsed)
            log(f"Stored historical chat archive ({os.path.basename(historical_chat)}): {len(parsed)} messages")
    # De-duplicate overlapping exports (e.g. master archive + weekly extract).
    seen_chat = set()
    unique_chat = []
    for msg in sorted(chat, key=lambda m: m["ts"]):
        sig = (msg["ts"], msg["sender"], msg["text"])
        if sig not in seen_chat:
            seen_chat.add(sig)
            unique_chat.append(msg)
    chat = unique_chat
    seen_wa = set()
    whatsapp_chat = [m for m in sorted(whatsapp_chat, key=lambda x: x["ts"])
                     if not ((m["ts"], m["sender"], m["text"]) in seen_wa
                             or seen_wa.add((m["ts"], m["sender"], m["text"])))]
    log(f"Combined chat history: {len(chat)} unique messages read; WhatsApp TXT event source: {len(whatsapp_chat)} messages")

    well_lift = {w: lift for lift, d in wells.items() for w in d}
    data_master = os.path.join(DATA, "settings", "wells_master.xlsx")
    if not os.path.exists(data_master):
        os.makedirs(os.path.dirname(data_master), exist_ok=True)
        if os.path.exists(os.path.join(SETTINGS, "wells_master.xlsx")):
            shutil.copyfile(os.path.join(SETTINGS, "wells_master.xlsx"), data_master)
    master = load_master(data_master, well_lift)

    results = []
    for lift in ("ESP", "RRL", "NF"):
        for w in sorted(wells[lift], key=lambda x: x.upper()):
            m = dict(master.get(wkey(w), {}) or {})
            rec0 = pump_recs.get(wkey(w)) if lift == "ESP" else None
            if rec0 and not m.get("Nameplate amps") and rec0.get("np_a"):
                m["Nameplate amps"] = rec0["np_a"]
            results.append(an.analyse_well(w, lift, wells[lift][w], t0, t1, rules, m, overrides))
            log(f"  {lift:3s} {w:16s} downtime {results[-1]['down_pct']:6.2f}%  ({results[-1]['mode']})")

    daily_event_rows, daily_conflicts = [], []
    md_files = [p for p in files["chat"] if os.path.splitext(p)[1].lower() in (".md", ".markdown")]
    if md_files:
        md_applied, md_conflicts = [], []
        for md_path in md_files:
            a_rows, a_conflicts = apply_md_events(md_path, results, t0, t1, log)
            md_applied.extend(a_rows); md_conflicts.extend(a_conflicts)
        daily_event_rows, daily_conflicts = md_applied, md_conflicts
        log(f"Weekly MD Daily Surveillance evidence: applied {len(daily_event_rows)} event(s); {len(daily_conflicts)} well(s) need reconciliation.")
    if files["daily"]:
        if len(files["daily"]) > 1:
            log("More than one Daily Summary workbook supplied; using the first file only.")
        daily_event_rows, daily_conflicts = apply_daily_events(files["daily"][0], results, t0, t1)
        log(f"Daily Summary: applied {len(daily_event_rows)} merged downtime event(s); {len(daily_conflicts)} conflict(s) require review.")

    per_chat, chat_events = an.link_chat(chat, [r["well"] for r in results], t0, t1)

    # Downtime Events are sourced exclusively from explicit WhatsApp stop/restart
    # status messages. ForeSite and Daily Summary events are deliberately excluded.
    def whatsapp_status(body):
        lines = [str(x).strip().lstrip("*-•· ").strip() for x in body.splitlines() if str(x).strip()]
        stop_re = re.compile(
            r"^(?:(?:the )?well (?:has |is |was )?(?:stopped(?: again)?|shut ?down|shutdown|tripped)(?:[.! ]|$)"
            r"|(?:the )?well is currently experiencing an? idle cycle\b"
            r"|after investigation, (?:the )?well stopped(?: due to.*)?)", re.I)
        run_re = re.compile(
            r"^(?:(?:the )?well (?:has |is |was )?(?:restarted(?: again)?|returned to (?:running|run|flow)(?: status)?|back to (?:running|run|flow)|resumed operation|back to normal running)(?:[.! ]|$)"
            r"|following .*?, (?:the )?well is operated currently\b)", re.I)
        # A status sentence is required; descriptive/history text such as "tried to
        # run after W/O ... stopped again" is not treated as a timestamped event.
        if any(stop_re.search(x) for x in lines):
            return "stop"
        if any(run_re.search(x) for x in lines):
            return "restart"
        return None

    wa_events, last_context = [], None
    open_stops = {}
    name_lookup = {wkey(r["well"]): r for r in results}
    for msg in sorted(whatsapp_chat, key=lambda x: x["ts"]):
        tagged_keys = [wkey(w) for w in msg.get("tag_wells", []) if wkey(w) in name_lookup]
        explicit_keys = [k for k, rr in name_lookup.items()
                         if re.search(r"(?<![A-Z0-9])" + re.escape(rr["well"]) + r"(?![A-Z0-9])",
                                      msg.get("text", ""), re.I)]
        keys = list(dict.fromkeys(tagged_keys + explicit_keys))
        if keys:
            last_context = (keys, msg["ts"])
        elif last_context and msg["ts"] - last_context[1] <= pd.Timedelta(hours=3):
            # WhatsApp follow-up replies often say only "the well restarted".
            # Attach only these generic status sentences to the immediately
            # preceding well context; never use this for observation messages.
            if re.search(r"\bthe well\b", msg.get("text", ""), re.I):
                keys = last_context[0]
        status = whatsapp_status(msg.get("text", ""))
        if not status or not keys:
            continue
        for key in keys:
            rr = name_lookup[key]
            if status == "stop":
                if key not in open_stops:
                    open_stops[key] = msg["ts"]
            else:
                start = open_stops.pop(key, None)
                if start is not None and msg["ts"] > start:
                    clip_start, clip_end = max(start, t0), min(msg["ts"], t1)
                    if clip_end > clip_start:
                        wa_events.append({"well": rr["well"], "lift": rr["lift"], "start": start,
                                          "end": msg["ts"], "dur_h": (msg["ts"]-start).total_seconds()/3600,
                                          "source": "WhatsApp TXT", "note": ""})
    for key, start in open_stops.items():
        rr = name_lookup[key]
        clip_start, clip_end = max(start, t0), t1
        if clip_end > clip_start:
            wa_events.append({"well": rr["well"], "lift": rr["lift"], "start": start,
                              "end": pd.NaT, "dur_h": (clip_end-clip_start).total_seconds()/3600,
                              "source": "WhatsApp TXT", "note": "No WhatsApp restart message found; event remains open."})

    # ---- dynamometer cards (optional screenshots, last uploaded one is reused)
    today = pd.Timestamp.today().normalize()
    dyna_saved, dyna_unmatched = dy.store_uploads(files["dyna"], [r["well"] for r in results if r["lift"] == "RRL"],
                                                  DATA, today)
    if dyna_unmatched:
        log("  Dynacard files not matched to an RRL well: " + ", ".join(dyna_unmatched))

    # ---- per-well report fields
    rows, test_info = [], []
    for r in results:
        k = r["key"]
        alias = (master.get(k, {}) or {}).get("Test sheet name")
        test_key = wkey(alias) if alias else k
        t = an.select_test(tests, test_key, t0, t1, rules)
        history = an.select_test_history(tests, test_key, t1, 4) if r["lift"] == "ESP" else []
        history_chart = None
        if r["lift"] == "ESP" and history:
            history_chart = os.path.join(tmp, f"{k}_production_history.png")
            ch.production_history_chart(history, r["well"], history_chart)
        o = r["override"] or {}
        msgs = sorted(per_chat.get(k, []), key=lambda m: m["ts"])
        weekly_msgs = [m for m in msgs if t0 <= m["ts"] < t1]
        tagged = [m for m in weekly_msgs if m["tag_wells"]]
        rec = pump_recs.get(k) if r["lift"] == "ESP" else None
        pump_info, calc_cls = None, None
        if rec and not rec.get("incomplete"):
            df = r["df"] if r["df"] is not None else pd.DataFrame()

            def med(col, thr):
                if col not in df:
                    return None
                x = df[col].dropna()
                x = x[(x > thr) & (x.index >= t0) & (x.index < t1)]
                return float(x.median()) if len(x) else None
            weekly = {"freq": med("freq", num(rules["esp_freq_run_min"], 1)), "amps": med("amps", num(rules["esp_amps_run_min"], 2)),
                      "pip": med("pip", 0), "mtemp": med("mtemp", 0),
                      "rate": float(t["liq"]) if t and not pd.isna(t["liq"]) else None,
                      "bsw": float(t["bsw"]) if t and not pd.isna(t["bsw"]) else None}
            a = pp.assess(rec, weekly, rules)
            calc_cls = a["cls"]
            curve = curves.get(wkey(rec["pump_model"]))
            pchart = os.path.join(tmp, f"{k}_pump.png")
            ch.pump_chart(rec, a, curve, pchart)
            age = (t1 - rec["applicable"]).days if not pd.isna(rec["applicable"]) else None
            foot = (f"Source: ForeSite ESP analysis report {rec['file']} (applicable date "
                    f"{rec['applicable']:%d-%b-%Y}, analysis run {rec['analysis_date']:%d-%b-%Y}). "
                    "Pump operating range is scaled with frequency; weekly liquid rate is the last well test."
                    + ("" if curve is not None else " No pump head curve loaded (settings/pump_curves.xlsx)."))
            pump_info = {"rec": rec, "a": a, "equip": pp.equipment_rows(rec), "design": pp.design_rows(rec, a, weekly, t),
                         "chart": pchart, "foot": foot, "age": age, "curve": curve is not None, "weekly": weekly}
        op = o.get("Operating point") or calc_cls or an.operating_point(tagged) or "-"
        stopped = r["down_pct"] >= 99
        status_note = (o.get("Status note") or "").strip()
        bullets = list(r["bullets"])
        if t and not pd.isna(t["oil"]):
            bw = "" if pd.isna(t["bsw"]) else f", water cut {t['bsw']:.0f}%"
            lq = "" if pd.isna(t["liq"]) else f"{t['liq']:.0f} bfpd, "
            bullets.insert(0, f"Last well test ({t['date'].strftime('%d-%b')}): {lq}{t['oil']:.0f} bopd{bw}.")
        if pump_info:
            pos = 1 if bullets and bullets[0].startswith("Last well test") else 0
            for i, bl in enumerate(pp.pump_bullets(rec, pump_info["a"], pump_info["weekly"])):
                bullets.insert(pos + i, bl)
        if o.get("Extra comment"):
            bullets.append(professional_comment(o["Extra comment"]))
        obs_msg = next((m for m in reversed(tagged) if m["obs"]), None)
        if obs_msg:
            for statement in obs_msg["obs"][:3]:
                cleaned = professional_comment(statement)
                if cleaned and cleaned not in bullets:
                    bullets.append(cleaned)
        rec_msgs = [m for m in reversed(tagged) if m["recs"]]
        recs, recs_date = [], ""
        for m in rec_msgs:
            for x in m["recs"]:
                if x not in recs:
                    recs.append(x)
            recs_date = recs_date or short(m["ts"])
        use_chat = bool(rules.get("include_chat_comments", True))
        row = {
            "well": r["well"], "lift": r["lift"], "down_pct": r["down_pct"], "state_end": r["state_end"],
            "down_h": r["down_h"], "uptime_h": r["uptime_h"], "unknown_h": r["unknown_h"],
            "oil": "" if not t or pd.isna(t["oil"]) else f"{t['oil']:.0f}",
            "gas": an.fmt_gas(t["gas"]) if t else "-",
            "bsw": "" if not t or pd.isna(t["bsw"]) else (f"{t['bsw']:.0f}" if t["bsw"] >= 10 else f"{t['bsw']:.1f}"),
            "op_point": op, "test_date": short(t["date"]) if t else "-",
            "status_text": status_note or "Stopped", "status_note": status_note, "bullets": bullets,
            "pump": pump_info, "production_history": history, "history_chart": history_chart,
            "dyna": dy.pick(DATA, k, dyna_saved.get(k, []), today, num(rules["dyna_old_days"], 14)) if r["lift"] == "RRL" else None,
            "obs": [x for x in obs_msg["obs"] if not (x.endswith(":") and len(x) < 70)] if (use_chat and obs_msg) else [], "obs_date": short(obs_msg["ts"]) if obs_msg else "",
            "recs": recs if use_chat else [], "recs_date": recs_date, "chart": os.path.join(tmp, f"{k}.png") if r["has_data"] else None,
        }
        rows.append(row)
        test_info.append({"Well": r["well"], "Lift": r["lift"], "Test used": t["date"].date() if t else None,
                          "Test age (days)": t["age_days"] if t else None,
                          "Tests inside report week": t["n_in_window"] if t else 0,
                          "BOPD": t["oil"] if t else None, "BFPD": t["liq"] if t else None, "BS&W": t["bsw"] if t else None,
                          "Suggested test-sheet name": "" if t else an.suggest_names(tests, k),
                          "Flag": "no test found" if not t else ("old test" if t["age_days"] > num(rules["old_test_days"], 30) else "")})
        if row["chart"]:
            ch.well_chart(r, t0, t1, row["chart"])

    # ---- summary data
    counts = {"total": len(results), **{l: sum(1 for r in results if r["lift"] == l) for l in ("ESP", "RRL", "NF")}}
    rs = {l: (sum(1 for r in results if r["lift"] == l and r["down_pct"] < 99 and r["state_end"] != "Stopped"),
              sum(1 for r in results if r["lift"] == l and (r["down_pct"] >= 99 or r["state_end"] == "Stopped")))
          for l in ("ESP", "RRL", "NF") if counts[l]}
    names = [r["well"] for r in results]
    charts = {"running": os.path.join(tmp, "_running.png"), "downtime": os.path.join(tmp, "_downtime.png"),
              "uptime": os.path.join(tmp, "_uptime.png")}
    # The Overview rows are the single source for all runtime charts.
    total_h = (t1 - t0).total_seconds() / 3600
    by_lift = {lift: {"uptime": sum(float(x["uptime_h"]) for x in rows if x["lift"] == lift),
                      "downtime": sum(float(x["down_h"]) for x in rows if x["lift"] == lift)}
               for lift in ("ESP", "RRL", "NF") if any(x["lift"] == lift for x in rows)}
    rs = {lift: (sum(1 for x in rows if x["lift"] == lift and x["down_pct"] < 99),
                 sum(1 for x in rows if x["lift"] == lift and x["down_pct"] >= 99))
          for lift in by_lift}
    ch.running_stopped_chart(rs, charts["running"])
    ch.bar_chart([x["well"] for x in rows], [x["down_h"] for x in rows],
                 "Downtime (hours)", charts["downtime"], "hours", color=ch.RED, fmt="{:.1f}")
    ch.bar_chart([x["well"] for x in rows], [x["uptime_h"] for x in rows],
                 "Uptime (hours)", charts["uptime"], "hours", ref=total_h, fmt="{:.0f}")
    charts["lift_pies"] = {}
    for lift, values in by_lift.items():
        pie_path = os.path.join(tmp, f"_{lift.lower()}_uptime_downtime.png")
        ch.uptime_downtime_pie(lift, values["uptime"], values["downtime"], pie_path)
        charts["lift_pies"][lift] = pie_path

    ev_rows = []
    for e in wa_events:
        ev_rows.append({"well": e["well"], "lift": e["lift"],
                        "start": e["start"].strftime("%d-%b %H:%M"),
                        "end": "still stopped" if pd.isna(e["end"]) else e["end"].strftime("%d-%b %H:%M"),
                        "dur_h": e["dur_h"], "source": e["source"], "note": e["note"],
                        "_ts": e["start"]})
    ev_rows.sort(key=lambda e: (e["well"], e["_ts"]))

    rec_rows = []
    for row in rows:
        for x in row["recs"][:3]:
            rec_rows.append({"well": row["well"], "lift": row["lift"], "date": row["recs_date"], "text": x})

    exc = []
    stopped = [r["well"] for r in results if r["down_pct"] >= 99]
    if stopped:
        exc.append("Stopped for the whole week: " + ", ".join(stopped) + ".")
    with_dt = [f"{r['well']} ({r['down_pct']:.1f}%)" for r in results if 0 < r["down_pct"] < 99]
    if with_dt:
        exc.append("Wells with downtime: " + ", ".join(with_dt) + ".")
    nodata = [r["well"] for r in results if not r["has_data"]]
    if nodata:
        exc.append("No Foresite data for: " + ", ".join(nodata) + ".")
    low = [r["well"] for r in results if r["mode"].startswith("secondary")]
    if low:
        exc.append("Downtime judged from secondary signals only (power parameters missing): " + ", ".join(low) + ".")
    old = [t["Well"] for t in test_info if t["Flag"] == "old test"]
    if old:
        exc.append(f"Rates from a test older than {num(rules['old_test_days'], 30):.0f} days: " + ", ".join(old) + ".")

    oor = [f"{x['well']} ({x['op_point']})" for x in rows if x["pump"] and x["pump"]["a"]["cls"] not in (None, "In range")]
    if oor:
        exc.append("Operating point outside the middle of the pump range: " + ", ".join(oor) + ".")
    if dyna_unmatched:
        exc.append("Dynacard files not matched to an RRL well (put the well name in the file name): "
                   + ", ".join(dyna_unmatched) + ".")
    quality_rows = []
    for r in results:
        df = r["df"]
        if df is None or df.empty:
            quality_rows.append({"well": r["well"], "issue": "No telemetry received",
                                 "classification": "Data availability", "impact": "Well operating state cannot be established from the available export.",
                                 "action": "Check communication, acquisition status and tag mapping."})
            continue
        # Identify periods confirmed as running by the selected operating-state logic.
        idx = pd.date_range(t0, t1, freq="min", inclusive="left")
        running_mask = r.get("run_mask", pd.Series(False, index=idx)).reindex(idx, fill_value=False)
        if r["state_end"] == "Unknown" and not running_mask.any():
            running_mask[:] = False
        # Only call a parameter a zero/stale issue when the well is independently classified as running.
        for col in ("pip", "mtemp", "itemp", "dhp", "dht", "vib", "vibz"):
            if col not in df:
                continue
            sig = an.step_series(df[col], idx)
            run_samples = sig[running_mask.reindex(idx, fill_value=False)]
            if len(run_samples) and (run_samples.notna().mean() < 0.5 or (run_samples.notna().any() and (run_samples.dropna() <= 0).mean() > 0.8)):
                quality_rows.append({"well": r["well"], "issue": f"{col.upper()} sensor is zero or not updating while the well is running",
                                     "classification": "Potential sensor / telemetry issue",
                                     "impact": "The sensor trend is not reliable for assessing downhole operating conditions during confirmed running periods.",
                                     "action": "Verify sensor health, signal scaling, RTU communication and ForeSite tag mapping."})
        surface_cols = ("thp", "csg", "fpress")
        surface_available = [c for c in surface_cols if c in df and df[c].notna().any()]
        if not surface_available:
            quality_rows.append({"well": r["well"], "issue": "Surface pressure parameters unavailable",
                                 "classification": "Data availability", "impact": "Surface pressure performance cannot be assessed for this well.",
                                 "action": "Check surface transmitters, RTU inputs and ForeSite tag mapping."})
        if r["lift"] == "ESP":
            power_cols = [c for c in ("amps", "freq") if c in df and df[c].notna().any()]
            if not power_cols:
                issue = ("Power parameters unavailable / not updating while the well is running"
                         if running_mask.any() else "Power parameters unavailable")
                quality_rows.append({"well": r["well"], "issue": issue,
                                     "classification": "Data availability", "impact": "Electrical operating condition is being assessed from vibration fallback where available; power trends cannot be reviewed.",
                                     "action": "Restore motor current and frequency telemetry; verify VSD/RTU communication and tag mapping."})
            else:
                for col in power_cols:
                    sig = an.step_series(df[col], idx)
                    run_idx = running_mask.reindex(idx, fill_value=False)
                    # stale / absent electrical samples during running windows
                    if run_idx.any() and sig[run_idx].isna().mean() > 0.2:
                        quality_rows.append({"well": r["well"], "issue": f"{col.upper()} not updated during confirmed running periods",
                                             "classification": "Telemetry quality issue", "impact": "Power monitoring is incomplete while the well is classified as running.",
                                             "action": "Check VSD communication, RTU polling and the corresponding ForeSite tag."})

    # Data Quality is intentionally sourced only from the latest Weekly MD screenshot.
    if md_files:
        quality_rows = load_latest_md_quality_issues(md_files[-1], [r["well"] for r in results], log)
    else:
        quality_rows = []

    ctx = {"title": str(rules["report_title"]), "period": period, "prepared_by": str(rules["prepared_by"]),
           "assets": ASSETS, "tmp": tmp, "rows": rows, "counts": counts, "charts": charts, "events": ev_rows,
           "recs": rec_rows, "exceptions": exc, "quality": quality_rows,
           "daily_conflicts": daily_conflicts,
           "lift_summaries": {l: {"total": sum(1 for x in results if x["lift"] == l),
                                  "running": sum(1 for x in results if x["lift"] == l and x["state_end"] == "Running"),
                                  "stopped": sum(1 for x in results if x["lift"] == l and x["state_end"] == "Stopped"),
                                  "unknown": sum(1 for x in results if x["lift"] == l and x["state_end"] == "Unknown"),
                                  "downtime_h": sum(x["down_h"] for x in results if x["lift"] == l)}
                             for l in ("ESP", "RRL", "NF")}}
    out_docx = os.path.join(OUTPUT, f"{rules['report_prefix']}_{t0.day}_{t0.strftime('%b')}_to_"
                                    f"{(t1 - pd.Timedelta(days=1)).day}_{(t1 - pd.Timedelta(days=1)).strftime('%b')}.docx")
    out_performance = out_docx.replace(".docx", "_EDITABLE_PERFORMANCE.xlsx")
    build_performance_workbook(rows, (t1 - t0).total_seconds() / 3600, out_performance)
    log(f"Editable performance workbook: {out_performance}")
    build_report(ctx, out_docx, embedded_workbook_path=out_performance)
    log(f"Word report with embedded editable Excel workbook: {out_docx}")

    # ---- check file
    out_xlsx = out_docx.replace(".docx", "_CHECK.xlsx").replace(rules["report_prefix"], "check_" + rules["report_prefix"])
    summary = pd.DataFrame([{
        "Well": r["well"], "Lift": r["lift"], "Downtime % (used)": round(r["down_pct"], 2),
        "Downtime % (calculated)": round(r["calc_down_pct"], 2), "Downtime h": round(r["down_h"], 2),
        "Uptime h": round(r["uptime_h"], 2), "Unknown h": round(r.get("unknown_h", 0), 2),
        "Stops": len(r["events"]), "State at end": r["state_end"],
        "Method": r["mode"], "Notes": " | ".join(r["notes"])} for r in results])
    events = pd.DataFrame([{"Well": e["well"], "Lift": e["lift"], "Stop": e["start"], "Restart": e["end"],
                            "Duration (h)": round(e["dur_h"], 3), "Evidence source": e["source"],
                            "Engineering comment": e["note"]} for e in ev_rows])
    cov = []
    for r in results:
        df = r["df"]
        if df is None or df.empty:
            cov.append({"Well": r["well"], "Channel": "(no data)", "Readings": 0})
            continue
        for c in df.columns:
            s = df[c].dropna()
            cov.append({"Well": r["well"], "Channel": c, "Readings": len(s),
                        "Min": s.min() if len(s) else None, "Median": s.median() if len(s) else None,
                        "Max": s.max() if len(s) else None, "Zero readings": int((s <= 0).sum())})
    pump_check = pd.DataFrame([{
        "Well": x["well"], "Report file": x["pump"]["rec"]["file"], "Applicable date": x["pump"]["rec"]["applicable"].date(),
        "Report age (days)": x["pump"]["age"], "Pump": x["pump"]["rec"].get("pump_model"), "Stages": x["pump"]["rec"].get("stages"),
        "Range min (bpd)": round(x["pump"]["a"]["qmin"]), "Range max (bpd)": round(x["pump"]["a"]["qmax"]),
        "Frequency used (Hz)": round(x["pump"]["a"]["f"], 1), "Weekly rate (bpd)": x["pump"]["a"]["q"],
        "Position in range (%)": None if x["pump"]["a"]["pos_pct"] is None else round(x["pump"]["a"]["pos_pct"]),
        "Operating point (calculated)": x["pump"]["a"]["cls"], "ForeSite report status": x["pump"]["rec"].get("status"),
        "Head curve loaded": x["pump"]["curve"]} for x in rows if x["pump"]])
    dyna_check = pd.DataFrame([{"Well": x["well"], "Dynacard files": ", ".join(os.path.basename(p) for p in x["dyna"]["paths"]),
                                "Status": x["dyna"]["status"], "Date": x["dyna"]["date"].date()}
                               for x in rows if x["dyna"]] + [{"Well": "(not matched)", "Dynacard files": u, "Status": "ignored"}
                                                              for u in dyna_unmatched])
    ch_ev = pd.DataFrame(chat_events)
    intelligence_rows = build_evidence(results, chat, test_info, quality_rows, daily_conflicts, t0, t1)
    intelligence = pd.DataFrame(intelligence_rows)
    log(f"Evidence intelligence: {len(intelligence_rows)} cross-source evidence item(s) indexed; downtime percentages unchanged.")
    with pd.ExcelWriter(out_xlsx, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="Downtime summary", index=False)
        events.to_excel(xw, sheet_name="Downtime events", index=False)
        pd.DataFrame(test_info).to_excel(xw, sheet_name="Well test used", index=False)
        pd.DataFrame(cov).to_excel(xw, sheet_name="Data coverage", index=False)
        ch_ev.to_excel(xw, sheet_name="Event context", index=False)
        intelligence.to_excel(xw, sheet_name="AI Evidence Review", index=False)
        pd.DataFrame(daily_event_rows).to_excel(xw, sheet_name="Daily Summary events", index=False)
        pd.DataFrame(daily_conflicts).to_excel(xw, sheet_name="Daily Summary conflicts", index=False)
        pump_check.to_excel(xw, sheet_name="Pump data", index=False)
        dyna_check.to_excel(xw, sheet_name="Dynacards", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col[:60])
                ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 70)
    log(f"Check file: {out_xlsx}")
    log("Done.")
    return out_docx, out_xlsx, out_performance


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        print("\nThe tool stopped with an error. Please send the message above (and the input files) for a fix.")
