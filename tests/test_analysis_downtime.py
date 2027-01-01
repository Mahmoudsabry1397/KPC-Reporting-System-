import pandas as pd

from tool.analysis import downtime_esp


def _rules():
    return {
        "esp_amps_run_min": 2,
        "esp_freq_run_min": 1,
        "esp_min_stop_min": 5,
    }


def test_single_zero_power_channel_without_vibration_is_unknown_not_downtime():
    idx = pd.date_range("2026-12-21 06:00", periods=20, freq="min")
    df = pd.DataFrame({"amps": [0.0] * 20}, index=idx)

    result, mode, notes = downtime_esp(df, idx, _rules())

    events, down_mask, run_mask, evidence_mask = result
    assert events == []
    assert not down_mask.any()
    assert not evidence_mask.any()
    assert not run_mask.any()
    assert any("Only one power channel" in note for note in notes)


def test_single_zero_power_channel_with_zero_vibration_is_corroborated_stop():
    idx = pd.date_range("2026-12-21 06:00", periods=20, freq="min")
    df = pd.DataFrame({"amps": [0.0] * 20, "vib": [0.0] * 20}, index=idx)

    result, _, _ = downtime_esp(df, idx, _rules())

    events, down_mask, _, evidence_mask = result
    assert len(events) == 1
    assert down_mask.all()
    assert evidence_mask.all()


def test_single_zero_power_channel_with_running_vibration_is_running():
    idx = pd.date_range("2026-12-21 06:00", periods=20, freq="min")
    df = pd.DataFrame({"amps": [0.0] * 20, "vib": [0.2] * 20}, index=idx)

    result, _, _ = downtime_esp(df, idx, _rules())

    events, down_mask, run_mask, evidence_mask = result
    assert events == []
    assert not down_mask.any()
    assert run_mask.all()
    assert evidence_mask.all()


def test_two_zero_power_channels_remain_valid_shutdown_evidence():
    idx = pd.date_range("2026-12-21 06:00", periods=20, freq="min")
    df = pd.DataFrame({"amps": [0.0] * 20, "freq": [0.0] * 20}, index=idx)

    result, _, _ = downtime_esp(df, idx, _rules())

    events, down_mask, _, evidence_mask = result
    assert len(events) == 1
    assert down_mask.all()
    assert evidence_mask.all()
