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
        "text": "PTAH-29ST | ESP\nPower parameters unavailable after VSD replacement.",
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
