import pandas as pd
from tool.daily_summary import load_daily_events, apply_daily_events


def test_adjacent_daily_windows_merge_and_explicit_review_is_held():
    path = 'tests/fixtures/daily_summary_fixture.xlsx'
    t0 = pd.Timestamp('2026-12-21 06:00')
    t1 = pd.Timestamp('2026-12-28 06:00')
    events = load_daily_events(path, t0, t1)
    assert len(events) == 3
    assert all((e['end'] - e['start']).total_seconds() == 168 * 3600 for e in events)
    results = [{
        'well': 'MENES-31', 'key': 'MENES31', 'calc_down_pct': 91.9,
        'down_pct': 91.9, 'down_min': 0, 'down_h': 0, 'uptime_h': 0,
        'unknown_h': 5.4, 'events': [], 'notes': [], 'state_end': 'Unknown', 'mode': 'ForeSite'
    }]
    applied, conflicts = apply_daily_events(path, results, t0, t1)
    assert len(applied) == 1 and applied[0]['Duration (h)'] == 168
    assert results[0]['down_pct'] == 100
    assert results[0]['down_h'] == 168
    assert results[0]['uptime_h'] == 0 and results[0]['unknown_h'] == 0
    assert any(x['well'] == 'BERENICE-17' for x in conflicts)
