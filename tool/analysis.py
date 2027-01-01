"""Analysis: report window, downtime per lift type, statistics, draft comments, tests, chat."""
import re
import numpy as np
import pandas as pd
from .config import wkey, num


# ------------------------------------------------------------------ window / helpers
def report_window(all_dfs, rules):
    start = str(rules.get("report_start") or "").strip()
    if start:
        t0 = pd.Timestamp(start)
    else:
        firsts = [df.index.min() for df in all_dfs if len(df)]
        t0 = min(firsts).floor("D") if firsts else pd.Timestamp.today().floor("D")
    days = int(num(rules.get("report_days"), 7))
    return t0, t0 + pd.Timedelta(days=days)


def step_series(s, idx):
    """Foresite logs on change: forward-fill each channel over a 1-minute grid."""
    s = s.dropna()
    if s.empty:
        return pd.Series(np.nan, index=idx)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    gaps = s.index.to_series().diff().dt.total_seconds().dropna()
    cadence = float(gaps[gaps > 0].median()) if (gaps > 0).any() else 600.0
    max_age_min = int(min(max(3 * cadence / 60.0, 60.0), 360.0))
    return s.reindex(s.index.union(idx)).sort_index().ffill(limit=max_age_min).reindex(idx)


def find_runs(mask, min_len):
    """Runs of True (minutes). Returns (events, filtered_mask, n_ignored)."""
    vals = mask.values.astype(int)
    d = np.diff(np.concatenate([[0], vals, [0]]))
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
    ix = mask.index
    ev, keep, ignored = [], np.zeros(len(vals), bool), 0
    for s, e in zip(starts, ends):
        dur = int(e - s)
        if dur >= min_len:
            ev.append({"start": ix[s], "end": ix[e - 1] + pd.Timedelta(minutes=1), "dur_min": dur})
            keep[s:e] = True
        else:
            ignored += 1
    return ev, pd.Series(keep, index=ix), ignored


def _live(df, col, thr, min_pts):
    if col not in df:
        return False
    s = df[col].dropna()
    return int((s > thr).sum()) >= min_pts


# ------------------------------------------------------------------ downtime engines
def downtime_esp(df, idx, rules):
    """ESP state: electrical tags take priority; vibration is the fallback when power is absent."""
    thr_a = num(rules["esp_amps_run_min"], 2)
    thr_f = num(rules["esp_freq_run_min"], 1)
    vib_thr = 0.07
    minstop = num(rules["esp_min_stop_min"], 5)
    notes = []
    if df is None or df.empty:
        return None, "no data", notes

    # Preserve zero values: zero electrical reading is evidence of a stopped ESP.
    power = []
    for col, thr in (("amps", thr_a), ("freq", thr_f)):
        if col in df and df[col].notna().any():
            power.append((col, step_series(df[col], idx), thr))

    if power:
        pvals = pd.concat([x[1].rename(x[0]) for x in power], axis=1)
        # A single power channel is not sufficient to call a well stopped:
        # zero amps OR zero frequency can also mean a missing/stale tag.
        # Require corroboration from vibration for a stop when only one power
        # channel is present. With both amps and frequency, both-low remains
        # valid stop evidence; either healthy channel confirms running.
        available = pvals.notna().any(axis=1)
        running = pvals.gt(pd.Series({c: th for c, _, th in power}), axis="columns").any(axis=1)
        mode = "power parameters (amps/frequency)"
        no_power = ~available
        vib_cols = [c for c in ("vib", "vibz") if c in df and df[c].notna().any()]
        vib = (pd.concat([step_series(df[c], idx).rename(c) for c in vib_cols], axis=1)
               if vib_cols else pd.DataFrame(index=idx))
        vib_valid = vib.notna().any(axis=1)
        vib_run = vib.gt(vib_thr).any(axis=1)

        if len(power) >= 2:
            down = available & ~running
            evidence_mask = available.copy()
            running_mask = available & running
        else:
            # One electrical channel: healthy values confirm running, but low
            # values need independent vibration corroboration before downtime.
            corroborated_stop = available & ~running & vib_valid & ~vib_run
            corroborated_run = available & ~running & vib_valid & vib_run
            down = corroborated_stop
            evidence_mask = (available & running) | corroborated_stop | corroborated_run
            running_mask = (available & running) | corroborated_run
            notes.append("Only one power channel is available; zero/low readings are treated as unclassified unless vibration independently corroborates the stopped state.")

        if vib_cols and no_power.any():
            vib_down = no_power & vib_valid & ~vib_run
            down = down | vib_down
            evidence_mask = evidence_mask | (no_power & vib_valid)
            running_mask = running_mask | (no_power & vib_valid & vib_run)
            if (no_power & vib_valid).any():
                mode += " with vibration fallback"
        elif no_power.any():
            notes.append("Power tags are missing for part of the reporting period and no usable vibration fallback exists; those intervals are unclassified.")
    else:
        vib_cols = [c for c in ("vib", "vibz") if c in df and df[c].notna().any()]
        if not vib_cols:
            notes.append("Power parameters and vibration readings are unavailable; downtime cannot be confirmed.")
            return None, "insufficient power/sensor evidence", notes
        vib = pd.concat([step_series(df[c], idx).rename(c) for c in vib_cols], axis=1)
        valid = vib.notna().any(axis=1)
        running = vib.gt(vib_thr).any(axis=1)
        down = valid & ~running
        evidence_mask = valid
        running_mask = valid & running
        mode = "vibration fallback (>0.07 running; zero/low stopped)"
        notes.append("Power parameters unavailable; ESP state inferred from vibration using 0.07 as the running threshold.")

    ev, keep, ignored = find_runs(down.fillna(False), minstop)
    if ignored:
        notes.append(f"{ignored} stop interval(s) shorter than {minstop:g} min ignored.")
    return (ev, keep, running_mask, evidence_mask), mode, notes


def downtime_rrl(df, idx, rules):
    thr = num(rules["rrl_spm_run_min"], 0.5)
    minstop = num(rules["rrl_min_stop_min"], 10)
    notes = []
    if df.empty:
        return None, "no data", notes
    signals = []
    if "spm" in df and _live(df, "spm", thr, 1):
        signals.append((step_series(df["spm"], idx) <= thr, "SPM"))
    if "maxload" in df and "minload" in df and _live(df, "maxload", 0, 3):
        signals.append(((step_series(df["maxload"], idx) <= 0) &
                        (step_series(df["minload"], idx) <= 0), "load"))
    if not signals:
        notes.append("No usable SPM or load data; downtime could not be confirmed.")
        return None, "no data", notes
    down = pd.concat([x[0].rename(x[1]) for x in signals], axis=1).all(axis=1)
    mode = " + ".join(x[1] for x in signals)
    if len(signals) == 1:
        notes.append(f"Downtime based on {signals[0][1]} only; verify against independent evidence.")
    ev, keep, ignored = find_runs(down, minstop)
    if ignored:
        notes.append(f"{ignored} idle/stop period(s) shorter than {minstop:g} min ignored.")
    return (ev, keep), mode, notes


# ------------------------------------------------------------------ stats helpers
def _pos(df, col, thr=1e-9):
    if col not in df:
        return pd.Series(dtype=float)
    s = df[col].dropna()
    return s[s > thr]


def _round5(x):
    return int(round(abs(x) / 5.0) * 5)


def _cv(s):
    return float(s.std() / s.mean() * 100) if len(s) > 3 and s.mean() else 0.0


def _first_last(s, hours=12):
    if len(s) < 6:
        return None, None
    a = s[s.index <= s.index[0] + pd.Timedelta(hours=hours)]
    b = s[s.index >= s.index[-1] - pd.Timedelta(hours=hours)]
    return float(a.median()), float(b.median())


def draft_bullets(r, rules, master):
    """Draft comments in the style of the existing report. r = result dict."""
    df, lift, b = r["df"], r["lift"], []
    pip_thr = num(rules["pip_change_flag_psi"], 15)
    amp_f, p_f = num(rules["amps_fluct_pct"], 4), num(rules["press_fluct_pct"], 5)
    if df is None or df.empty:
        return ["No Foresite data in the export for this well."]
    if lift == "ESP":
        if r["down_pct"] >= 99:
            return ["The well was stopped for the whole week."]
        if r["events"]:
            n, h = len(r["events"]), r["down_min"] / 60
            first = r["events"][0]["start"].strftime("%d-%b %H:%M")
            b.append(f"Well stopped {n} time(s) during the week, total downtime {h:.1f} h (first stop {first}).")
        if r["mode"].startswith("secondary"):
            b.append("Power parameters are not available.")
        pip = _pos(df, "pip")
        if len(pip) > 5:
            a, z = _first_last(pip)
            d = z - a
            if abs(d) >= pip_thr:
                b.append(f"PIP {'increased' if d > 0 else 'decreased'} gradually by around {_round5(d)} psi over last week.")
            elif _cv(pip) < 1.5:
                b.append(f"PIP stable around {pip.median():.0f} psi.")
            else:
                b.append("Slight variations in PIP.")
        amps = _pos(df, "amps", num(rules["esp_amps_run_min"], 2))
        if len(amps) > 5:
            npl = num(master.get("Nameplate amps"))
            cv = _cv(amps)
            if npl and amps.max() >= 0.85 * npl:
                b.append(f"Motor current is high reaching {amps.max():.0f} A (Motor Name Plate: {npl:.0f} A).")
            elif cv > amp_f:
                b.append(f"Motor amps fluctuating between {amps.quantile(.02):.0f} and {amps.quantile(.98):.0f} A.")
            elif cv > 1.0:
                b.append("Slight fluctuations in motor amp.")
            else:
                b.append(f"Motor amp stable around {amps.median():.0f} A.")
        thp = _pos(df, "thp")
        if len(thp) > 5 and _cv(thp) > p_f:
            b.append("Fluctuations in WHP over last week.")
        for c in ("vib", "vibz"):
            v = _pos(df, c)
            if len(v) > 20 and v.median() > 0 and v.quantile(.995) > 3 * v.median() and v.quantile(.995) - v.median() > 0.05:
                b.append("High vibration spikes observed.")
                break
        mt, lim = _pos(df, "mtemp"), num(master.get("Motor temp limit (F)"))
        if lim and len(mt) and mt.max() >= 0.95 * lim:
            b.append(f"Motor temperature reached {mt.max():.0f} F (limit {lim:.0f} F).")
        fr = _pos(df, "freq", num(rules["esp_freq_run_min"], 1))
        if len(fr):
            u = sorted(set(round(x, 1) for x in fr))
            b.append(f"Operating frequency {u[0]:g} Hz." if len(u) == 1 else
                     f"Operating frequency changed within {u[0]:g}-{u[-1]:g} Hz.")
        if not b:
            b.append("Stable pump performance over last week.")
    elif lift == "RRL":
        if r["events"]:
            n, tot = len(r["events"]), r["down_min"]
            b.append(f"{n} idle/stop cycle(s) during the week, total {tot:.0f} min (average {tot / n:.0f} min per cycle).")
        elif r["mode"] != "no data":
            b.append("No stops or idle cycles during the week.")
        fl = _pos(df, "fill")
        if len(fl) > 5:
            b.append(f"Pump fillage between {fl.quantile(.05):.0f}% and {fl.quantile(.95):.0f}% "
                     f"(average {fl.mean():.0f}%), minimum {fl.min():.0f}%.")
        sp = _pos(df, "spm", 0.5)
        if len(sp):
            u = sorted(set(round(x, 1) for x in sp))
            b.append(f"SPM {u[0]:g}." if len(u) == 1 else f"SPM changed between {u[0]:g} and {u[-1]:g}.")
        mx, mn = _pos(df, "maxload"), _pos(df, "minload")
        if len(mx) > 5 and len(mn) > 5:
            b.append(f"PPRL {mx.quantile(.02) / 1000:.1f}-{mx.quantile(.98) / 1000:.1f} klb, "
                     f"MPRL {mn.quantile(.02) / 1000:.1f}-{mn.quantile(.98) / 1000:.1f} klb.")
        fp = _pos(df, "fpress")
        if len(fp) > 5:
            b.append(f"Flowline pressure {fp.quantile(.02):.0f}-{fp.quantile(.98):.0f} psi"
                     + (" (fluctuating)." if _cv(fp) > p_f * 2 else "."))
        if not b:
            b.append("No SPM / load data available in the export.")
    else:  # NF
        dp = _pos(df, "dhp")
        if len(dp) > 5:
            b.append(f"Downhole gauge pressure {'stable' if _cv(dp) < 1 else 'varying'} around {dp.median():.0f} psi "
                     f"(range {dp.min():.0f}-{dp.max():.0f} psi).")
        dt = _pos(df, "dht")
        if len(dt):
            b.append(f"Downhole gauge temperature {dt.median():.0f} F.")
        if not any(c in df and df[c].notna().sum() > 3 for c in ("thp", "fpress")):
            b.append("Surface parameters (THP / flowline) are not available in the export.")
        if not b:
            b.append("No Foresite data in the export for this well.")
    return b


# ------------------------------------------------------------------ per-well analysis
def analyse_well(name, lift, df, t0, t1, rules, master, ovr):
    idx = pd.date_range(t0, t1, freq="min", inclusive="left")
    total = len(idx)
    r = {"well": name, "lift": lift, "key": wkey(name), "df": df, "events": [], "down_min": 0.0,
         "mode": "", "notes": [], "state_end": "Running", "has_data": df is not None and not df.empty}
    if df is not None and not df.empty:
        df = df[(df.index >= t0 - pd.Timedelta(days=1)) & (df.index < t1)]
        r["df"] = df
    if lift == "NF":
        r["mode"] = "NF rule: downtime fixed at 0%"
        if not rules.get("nf_downtime_zero", True) and r["has_data"]:
            r["notes"].append("NF downtime rule disabled but no NF engine exists yet: 0% used.")
    elif r["has_data"]:
        engine = downtime_esp if lift == "ESP" else downtime_rrl
        res, mode, notes = engine(df, idx, rules)
        r["mode"], r["notes"] = mode, notes
        if res:
            ev, keep = res[0], res[1]
            r["events"] = ev
            r["down_min"] = float(keep.sum())
            r["down_mask"] = keep
            if len(res) >= 4:
                run_mask, evidence_mask = res[2], res[3]
                r["run_mask"], r["evidence_mask"] = run_mask, evidence_mask
                if not bool(evidence_mask.iloc[-1]):
                    r["state_end"] = "Unknown"
                else:
                    r["state_end"] = "Running" if bool(run_mask.iloc[-1]) else "Stopped"
            else:
                r["state_end"] = "Stopped" if bool(keep.iloc[-1]) else "Running"
                r["run_mask"] = ~keep
                r["evidence_mask"] = pd.Series(True, index=idx)
        else:
            r["state_end"] = "Unknown"
            r["down_mask"] = pd.Series(False, index=idx)
    else:
        r["mode"] = "no data"
        r["state_end"] = "Unknown"
        r["notes"].append("No ForeSite data for this well in the input files; uptime/downtime cannot be determined.")
    r["window_min"] = total
    r["calc_down_pct"] = r["down_min"] / total * 100 if total else 0.0
    r["down_pct"] = r["calc_down_pct"]
    # manual overrides
    o = ovr.get(r["key"])
    r["override"] = o
    if o and o.get("Downtime %") not in (None, ""):
        raw = o["Downtime %"]
        v = num(str(raw).replace("%", "").strip())
        if v is not None:
            if isinstance(raw, (int, float)) and 0 < raw < 1:
                v = raw * 100  # Excel percentage cell (0.93 = 93%)
            r["down_pct"] = v
            r["down_min"] = r["down_pct"] / 100 * total
            r["notes"].append(f"Downtime overridden manually to {r['down_pct']:.1f}% (calculated {r['calc_down_pct']:.1f}%).")
            if r["down_pct"] >= 99:
                r["state_end"] = "Stopped"
    r["down_h"] = r["down_min"] / 60
    if o and o.get("Downtime %") not in (None, ""):
        # An approved manual override provides a complete reporting-period allocation.
        r["unknown_h"] = 0.0
        r["uptime_h"] = max(0.0, total / 60 - r["down_h"])
    elif "evidence_mask" in r:
        known_min = int(r["evidence_mask"].sum())
        r["unknown_h"] = max(0.0, (total - known_min) / 60)
        r["uptime_h"] = max(0.0, known_min / 60 - r["down_h"])
    elif r["state_end"] == "Unknown":
        r["unknown_h"] = total / 60
        r["uptime_h"] = 0.0
    else:
        r["unknown_h"] = 0.0
        r["uptime_h"] = max(0.0, total / 60 - r["down_h"])
    r["bullets"] = draft_bullets(r, rules, master)
    return r


# ------------------------------------------------------------------ tests
def select_test(tests, key, t0, t1, rules):
    if tests is None or tests.empty:
        return None
    sub = tests[tests["Key"] == key]
    if sub.empty:
        sub = tests[tests["Key"].str.startswith(key) | tests["Key"].apply(lambda k: k != "" and key.startswith(k) and len(k) > 4)]
    rule = str(rules.get("test_rule", "latest_on_or_before_end"))
    if rule == "latest_in_week":
        sub = sub[(sub["Date"] >= t0) & (sub["Date"] < t1)]
    else:
        sub = sub[sub["Date"] < t1]
    if sub.empty:
        return None
    row = sub.sort_values("Date").iloc[-1]
    return {"date": row["Date"], "oil": row["BOPD"], "liq": row["BFPD"], "bsw": row["BSW"], "gas": row["Gas"],
            "age_days": int((t1 - pd.Timedelta(days=1) - row["Date"]).days), "status": row["Status"],
            "n_in_window": int(((tests["Key"] == key) & (tests["Date"] >= t0) & (tests["Date"] < t1)).sum())}


def select_test_history(tests, key, t1, limit=4):
    """Return the latest valid well tests on or before the report end."""
    if tests is None or tests.empty:
        return []
    sub = tests[tests["Key"] == key].copy()
    if sub.empty:
        sub = tests[tests["Key"].str.startswith(key) |
                    tests["Key"].apply(lambda k: k != "" and key.startswith(k) and len(k) > 4)].copy()
    sub = sub[sub["Date"] < t1].sort_values("Date").tail(limit)
    out, previous = [], None
    for _, row in sub.iterrows():
        item = {"date": row["Date"], "oil": row["BOPD"], "liq": row["BFPD"],
                "bsw": row["BSW"], "gas": row["Gas"], "gor": row["GOR"], "status": row["Status"]}
        if previous is None:
            item["remark"] = "Latest available test in the selected history."
        else:
            remarks = []
            for field, label, unit in (("oil", "Oil rate", "BOPD"), ("liq", "Liquid rate", "BFPD"),
                                       ("bsw", "Water cut", "percentage points")):
                a, b = previous.get(field), item.get(field)
                if pd.notna(a) and pd.notna(b):
                    change = float(b) - float(a)
                    if abs(change) < 1e-9:
                        remarks.append(f"{label} remained broadly unchanged.")
                    else:
                        remarks.append(f"{label} {'increased' if change > 0 else 'decreased'} by {abs(change):.1f} {unit} versus the previous test.")
            item["remark"] = " ".join(remarks) or "Insufficient comparable values for a test-to-test assessment."
        out.append(item)
        previous = item
    return out


def fmt_gas(g):
    try:
        v = float(g)
        return f"{v:.2f}".rstrip("0").rstrip(".") if v else "-"
    except (TypeError, ValueError):
        return "-"


# ------------------------------------------------------------------ chat
def well_pattern(name):
    parts = [re.escape(p) for p in re.split(r"[^A-Za-z0-9]+", name) if p]
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-_]*".join(parts) + r"(?![0-9])", re.I) if parts else None


def link_chat(msgs, wells, t0, t1):
    """Returns per-well-key dict of messages, plus untagged keyword events."""
    pats = {wkey(w): well_pattern(w) for w in wells}
    per = {k: [] for k in pats}
    events = []
    kw = re.compile(r"stopp|shut|trip|restart|started|back to normal|w/o|workover|communication|restored|idle", re.I)
    for m in msgs:
        tagged = {wkey(w) for w in m["tag_wells"]}
        hits = set(k for k, p in pats.items() if p and p.search(m["text"]))
        if tagged:
            for k in tagged & set(pats):
                per[k].append(m)
        else:
            for k in hits:
                per[k].append(m)
            if kw.search(m["text"]):
                events.append({"ts": m["ts"], "wells": ", ".join(sorted(hits)) or "-",
                               "text": m["text"].replace("\n", " ")[:300]})
    return per, events


def operating_point(msgs):
    """Look for an operating-point statement in the most recent messages for a well."""
    for m in sorted(msgs, key=lambda x: x["ts"], reverse=True):
        t = m["text"].lower()
        if re.search(r"near[\s-]*down\s?thrust", t):
            return "Near Downthrust"
        if re.search(r"(in|at|operating in)\s*down\s?thrust", t):
            return "Downthrust"
        if re.search(r"up\s?thrust", t):
            return "Upthrust"
        if re.search(r"within (the )?ror|in range|operating in ror|in ror", t):
            return "In range"
    return None


def suggest_names(tests, key):
    """Closest well names in the test sheet (helps to fill 'Test sheet name' in wells_master.xlsx)."""
    import difflib
    if tests is None or tests.empty:
        return ""
    recent = tests[tests["Date"] >= tests["Date"].max() - pd.Timedelta(days=120)]
    names = recent.drop_duplicates("Key").set_index("Key")["Well"].to_dict()
    close = difflib.get_close_matches(key, list(names), n=3, cutoff=0.6)
    return " | ".join(names[c] for c in close)
