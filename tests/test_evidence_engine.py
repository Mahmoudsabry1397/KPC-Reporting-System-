import pandas as pd
from tool.evidence_engine import build_evidence


def test_evidence_register_keeps_communication_and_missing_power_out_of_downtime():
    results = [{
        "well": "PTAH-29ST", "key": "PTAH29ST", "lift": "ESP",
        "events": [], "state_end": "Running", "mode": "power parameters unavailable",
    }]
    chat = [{
        "ts": pd.Timestamp("2026-12-26 08:09"),
        "tag_wells": ["PTAH-29ST"],
        "text": "PTAH-29ST | ESP\\nPower parameters unavailable after VSD replacement.",
    }]
    quality = [{
        "well": "PTAH-29ST", "classification": "Data availability",
        "issue": "Power parameters unavailable while running",
        "impact": "Electrical trend cannot be reviewed.",
    }]
    rows = build_evidence(results, chat, [], quality, [], pd.Timestamp("2026-12-21"), pd.Timestamp("2026-12-28"))
    assert any(x["Category"] == "Power telemetry issue" for x in rows)
    assert any(x["Category"] == "Data availability" for x in rows)
    assert all("downtime" not in x["Category"].lower() for x in rows)


def test_evidence_register_includes_daily_conflicts_and_old_tests():
    results = [{"well": "BERENICE-17", "key": "BERENICE17", "events": [],
                "state_end": "Unknown", "mode": "no data"}]
    tests = [{"Well": "BERENICE-17", "Test used": pd.Timestamp("2026-10-01"),
              "Test age (days)": 88, "Flag": "old test"}]
    conflicts = [{"well": "BERENICE-17", "daily_pct": 98, "foresite_pct": 4,
                  "review": "Conflicting shutdown evidence; review required."}]
    rows = build_evidence(results, [], tests, [], conflicts,
                          pd.Timestamp("2026-12-21"), pd.Timestamp("2026-12-28"))
    categories = {x["Category"] for x in rows}
    assert "Cross-source conflict" in categories
    assert "Stale well test" in categories
    assert "Unclassified operating state" in categories


def test_trend_flatline_is_flagged_but_never_as_downtime():
    idx = pd.date_range("2026-12-21 06:00", periods=20, freq="min")
    df = pd.DataFrame({"amps": [42.0] * 20}, index=idx)
    results = [{
        "well": "BERENICE-22", "key": "BERENICE22", "events": [],
        "state_end": "Running", "mode": "primary", "df": df,
        "run_mask": pd.Series(True, index=idx),
    }]
    rows = build_evidence(results, [], [], [], [], idx[0], idx[-1])
    candidates = [x for x in rows if x["Category"] == "Trend anomaly candidate"]
    assert len(candidates) == 1
    assert "not downtime proof" in candidates[0]["Interpretation / guardrail"].lower()
    assert not any(x["Category"] == "Telemetry / shutdown interval" for x in rows)


def test_chat_message_can_create_more_than_one_evidence_category():
    results = [{"well": "PTAH-29ST", "key": "PTAH29ST", "events": [],
                "state_end": "Running", "mode": "primary"}]
    chat = [{
        "ts": pd.Timestamp("2026-12-26 08:09"),
        "tag_wells": ["PTAH-29ST"],
        "text": "PTAH-29ST stopped; communication lost and power parameters unavailable.",
    }]
    rows = build_evidence(results, chat, [], [], [], pd.Timestamp("2026-12-21"), pd.Timestamp("2026-12-28"))
    categories = {x["Category"] for x in rows}
    assert "Confirmed stop / shutdown" in categories
    assert "Communication / telemetry loss" in categories
    assert "Power telemetry issue" in categories
