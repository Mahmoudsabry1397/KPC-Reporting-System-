"""Unified, auditable evidence extraction across telemetry, chat, daily reports and well tests.

This is an explainable evidence layer, not a generative model. It deliberately does
not change downtime percentages; the engineering interval calculator remains the
single source of truth until evidence conflicts are resolved.
"""
from __future__ import annotations

import re
import pandas as pd
from .config import wkey


_RULES = [
    ("Confirmed stop / shutdown", re.compile(r"\b(stopped|shutdown|shut down|tripped|well down)\b", re.I), "High", "Possible operating-state transition"),
    ("Restart / returned to operation", re.compile(r"\b(restarted|back to running|returned to running|started up)\b", re.I), "High", "Possible operating-state transition"),
    ("Communication / telemetry loss", re.compile(r"\b(miscommunication|communication (lost|loss|restored)|no communication|offline|signal lost)\b", re.I), "High", "Data availability only; not downtime by itself"),
    ("Power telemetry issue", re.compile(r"\bpower\b.{0,50}\b(unavailable|not\s+available|missing)\b|\bamps?\s+(?:zero|unavailable|not\s+updating)\b|\bfrequency\s+(?:zero|unavailable|not\s+updating)\b", re.I), "Medium", "Electrical telemetry quality; not proof of shutdown"),
    ("Sensor / surface telemetry issue", re.compile(r"\b(sensor (issue|failure|zero|not updating)|surface parameters? (unavailable|not available)|pressure (sensor|parameters?) (zero|unavailable))\b", re.I), "Medium", "Sensor/data quality; not proof of shutdown"),
    ("Workover / rig activity", re.compile(r"\b(rig move|workover|w/o|under commissioning|waiting for commissioning)\b", re.I), "Medium", "Operational context; verify actual well status"),
]


def _snippet(value, limit=360):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def build_evidence(results, chat, test_info, quality_rows, daily_conflicts, t0, t1):
    """Build a cross-source evidence register with source, timestamp and confidence."""
    by_key = {r["key"]: r for r in results}
    rows = []

    def add(well, category, source, timestamp="", confidence="Medium", impact="", evidence=""):
        rows.append({
            "Well": well or "Unmatched",
            "Category": category,
            "Source": source,
            "Timestamp": timestamp,
            "Confidence": confidence,
            "Interpretation / guardrail": impact,
            "Evidence": _snippet(evidence),
        })

    # Telemetry-derived operating state and stop intervals.
    for r in results:
        for e in r.get("events", []):
            add(r["well"], "Telemetry / shutdown interval",
                e.get("source", "ForeSite trend analysis"),
                f'{e["start"]:%Y-%m-%d %H:%M} to {e["end"]:%Y-%m-%d %H:%M}',
                "High" if e.get("source") else "Medium",
                "Counted by the engineering downtime calculator.",
                e.get("evidence") or f'Duration {e.get("dur_min", 0):.0f} minutes.')
        if r.get("state_end") == "Unknown":
            add(r["well"], "Unclassified operating state", r.get("mode", "Telemetry"),
                f"{t0:%Y-%m-%d} to {t1:%Y-%m-%d}", "High",
                "Do not convert unknown time to downtime without independent shutdown evidence.",
                "Insufficient valid operating-state telemetry in part or all of the reporting window.")

    # Extract explicit and contextual statements from TXT/MD WhatsApp exports.
    for msg in chat or []:
        body = msg.get("text", "")
        tagged = [wkey(x) for x in msg.get("tag_wells", []) if wkey(x)]
        candidates = tagged or [k for k, r in by_key.items()
                                if re.search(r"(?<![A-Za-z0-9])" + re.escape(r["well"]) + r"(?![A-Za-z0-9])", body, re.I)]
        if not candidates:
            continue
        for key in candidates:
            r = by_key.get(key)
            if not r:
                continue
            ts = msg.get("ts")
            timestamp = ts.strftime("%Y-%m-%d %H:%M") if ts is not None and not pd.isna(ts) else ""
            for category, pattern, confidence, impact in _RULES:
                if pattern.search(body):
                    add(r["well"], category, "WhatsApp TXT/MD",
                        timestamp, confidence, impact, body)

    # Trend-based anomaly candidates. These are review flags, never downtime events.
    # Only inspect samples during independently confirmed running periods.
    for r in results:
        df = r.get("df")
        if df is None or df.empty:
            continue
        run_mask = r.get("run_mask")
        if run_mask is None:
            continue
        channels = {
            "amps": "Motor current",
            "freq": "Motor frequency",
            "pip": "Pump intake pressure",
            "thp": "Tubing head pressure",
            "csg": "Casing pressure",
            "mtemp": "Motor temperature",
            "vib": "Vibration",
        }
        for channel, label in channels.items():
            if channel not in df.columns:
                continue
            series = pd.to_numeric(df[channel], errors="coerce").dropna()
            if series.empty:
                continue
            mask = run_mask.reindex(series.index, method="nearest", tolerance=pd.Timedelta("10min")) if hasattr(run_mask, "reindex") else None
            if mask is None:
                continue
            active = series[mask.fillna(False).astype(bool)]
            if len(active) < 12:
                continue
            # A nearly constant signal over many running samples may indicate a frozen tag.
            med = float(active.median())
            spread = float(active.quantile(0.95) - active.quantile(0.05))
            scale = max(abs(med), 1.0)
            if spread <= max(scale * 0.002, 1e-6):
                add(r["well"], "Trend anomaly candidate", "ForeSite time-series analysis",
                    f"{active.index.min():%Y-%m-%d %H:%M} to {active.index.max():%Y-%m-%d %H:%M}",
                    "Low", "Potential flatlined tag while the well is independently classified as running; verify against raw signal and operating context. Not downtime proof.",
                    f"{label} has {len(active)} running samples with 5th-95th percentile spread {spread:.4g} around median {med:.4g}.")

    # Data quality flags are evidence, never shutdown events.
    for item in quality_rows or []:
        issue = str(item.get("issue", ""))
        classification = item.get("classification", "Data quality")
        # Keep the original quality classification and add a second, more
        # specific power-channel evidence row when applicable. These are
        # complementary labels, not mutually exclusive categories.
        add(item.get("well"), classification,
            "ForeSite channel coverage / quality checks", "", "Medium",
            item.get("impact", ""), issue)
        if re.search(r"\bpower\b", issue, re.I) and re.search(r"unavailable|missing|not available", issue, re.I):
            add(item.get("well"), "Power telemetry issue",
                "ForeSite channel coverage / quality checks", "", "Medium",
                "Electrical telemetry quality; not proof of shutdown.",
                issue)

    # Daily-summary disagreements must be visible rather than silently overridden.
    for item in daily_conflicts or []:
        add(item.get("well"), "Cross-source conflict", "Daily Surveillance Summary vs ForeSite",
            "", "High", item.get("review", ""),
            f"Daily status estimate: {item.get('daily_pct')}; ForeSite estimate: {item.get('foresite_pct')}.")

    # Well tests provide production context, not direct downtime proof.
    for item in test_info or []:
        if item.get("Test used") is None:
            add(item.get("Well"), "Well test missing", "Well test sheet", "", "Medium",
                "Production context unavailable; do not infer shutdown from a missing test.",
                "No valid well test selected for the reporting period.")
        elif item.get("Flag") == "old test":
            add(item.get("Well"), "Stale well test", "Well test sheet",
                str(item.get("Test used")), "Medium",
                "Use as historical production context only; it is not a shutdown timestamp.",
                f"Test age: {item.get('Test age (days)')} days.")

    # Stable ordering makes the audit sheet easy to review.
    rows.sort(key=lambda x: (x["Well"], x["Timestamp"], x["Category"], x["Source"]))
    return rows
