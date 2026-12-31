import pandas as pd
from PIL import Image, ImageDraw, ImageFont
from tool.daily_summary import load_md_events


def test_weekly_md_embedded_screenshot_shutdown_row_is_ocr_read(tmp_path):
    img = Image.new('RGB', (1800, 420), 'white')
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 42)
    except OSError:
        font = ImageFont.load_default()
    d.text((40, 25), 'Shutdown Events', fill='black', font=font)
    d.text((40, 115), 'Well             From                         To', fill='black', font=font)
    d.text((40, 205), 'BERENICE-17      21-Dec-2026 10:00 AM       22-Dec-2026 06:00 AM', fill='black', font=font)
    img_path = tmp_path / 'daily.png'
    img.save(img_path)
    md_path = tmp_path / 'weekly.md'
    md_path.write_text(f'![Daily Surveillance Summary]({img_path.name})', encoding='utf-8')
    events = load_md_events(str(md_path), pd.Timestamp('2026-12-21 00:00'), pd.Timestamp('2026-12-23 00:00'))
    assert any(e['key'] == 'BERENICE17' and e['start'] == pd.Timestamp('2026-12-21 10:00')
               and e['end'] == pd.Timestamp('2026-12-22 06:00') for e in events)


def test_explicit_shutdown_row_overrides_full_day_stopped_status(tmp_path, monkeypatch):
    import tool.daily_summary as ds
    img_path = tmp_path / 'daily.png'
    Image.new('RGB', (100, 100), 'white').save(img_path)
    md_path = tmp_path / 'weekly.md'
    md_path.write_text(
        'Daily Surveillance Summary\n'
        '(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\n'
        'Stopped Wells (1): BERENICE-17\n'
        'Miscommunication Wells (0): None\n'
        f'![Daily Summary]({img_path.name})', encoding='utf-8')
    monkeypatch.setattr(ds, '_ocr_lines', lambda _: [
        'Shutdown Events',
        'Well From To',
        'BERENICE-17 21-Dec-2026 10:00 AM 21-Dec-2026 02:00 PM',
    ])
    events = ds.load_md_events(str(md_path), pd.Timestamp('2026-12-21 06:00'),
                               pd.Timestamp('2026-12-22 06:00'))
    assert len(events) == 1
    assert events[0]['start'] == pd.Timestamp('2026-12-21 10:00')
    assert events[0]['end'] == pd.Timestamp('2026-12-21 14:00')


def test_till_now_shutdown_is_closed_at_reporting_window_end():
    from tool.daily_summary import _parse_event_line
    end = pd.Timestamp('2026-12-28 06:00')
    event = _parse_event_line(
        'BERENICE-17 27-Dec-2026 00:45 Till Now', 'test screenshot', end)
    assert event is not None
    assert event['start'] == pd.Timestamp('2026-12-27 00:45')
    assert event['end'] == end


def test_apply_events_keeps_original_end_state_when_shutdown_ended_earlier():
    from tool.daily_summary import _apply_events
    t0 = pd.Timestamp('2026-12-21 06:00')
    t1 = pd.Timestamp('2026-12-22 06:00')
    results = [{
        'well': 'BERENICE-17', 'key': 'BERENICE17', 'events': [], 'notes': [],
        'state_end': 'Unknown', 'unknown_h': 2.0, 'uptime_h': 0.0,
        'down_min': 0.0, 'down_h': 0.0, 'down_pct': 0.0,
        'evidence_mask': pd.Series(False, index=pd.date_range(t0, t1, freq='min', inclusive='left')),
    }]
    events = [{'well': 'BERENICE-17', 'key': 'BERENICE17',
               'start': pd.Timestamp('2026-12-21 10:00:30'),
               'end': pd.Timestamp('2026-12-21 11:30:30'),
               'source': 'Weekly MD screenshot', 'evidence': 'explicit row'}]
    _apply_events(events, results, t0, t1)
    assert results[0]['down_h'] == 1.5
    assert results[0]['state_end'] == 'Unknown'


def test_explicit_shutdown_does_not_discard_other_daily_stopped_windows(tmp_path, monkeypatch):
    import tool.daily_summary as ds
    img_path = tmp_path / 'daily.png'
    Image.new('RGB', (100, 100), 'white').save(img_path)
    md_path = tmp_path / 'weekly.md'
    md_path.write_text(
        '(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\nStopped Wells (1): MENES-31\nMiscommunication Wells (0): None\n'
        '(22-Dec-2026 6 AM) to (23-Dec-2026 6 AM)\nStopped Wells (1): MENES-31\nMiscommunication Wells (0): None\n'
        f'![Daily Summary]({img_path.name})', encoding='utf-8')
    monkeypatch.setattr(ds, '_ocr_lines', lambda _: [
        'Shutdown Events', 'Well From To',
        'MENES-31 22-Dec-2026 10:00 AM 22-Dec-2026 12:00 PM'])
    events = ds.load_md_events(str(md_path), pd.Timestamp('2026-12-21 06:00'), pd.Timestamp('2026-12-23 06:00'))
    # Day 1 remains a full 24-hour stopped status; day 2 uses the explicit 2-hour event.
    assert len(events) == 2
    assert events[0]['start'] == pd.Timestamp('2026-12-21 06:00')
    assert events[0]['end'] == pd.Timestamp('2026-12-22 06:00')
    assert events[1]['start'] == pd.Timestamp('2026-12-22 10:00')
    assert events[1]['end'] == pd.Timestamp('2026-12-22 12:00')


def test_daily_fleet_counts_mark_unlisted_wells_running(tmp_path):
    from tool.daily_summary import apply_md_events
    md_path = tmp_path / 'weekly.md'
    md_path.write_text(
        '(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\n'
        'Total Wells Tracked: 2\nRunning: 1\nStopped: 1\nMiscommunication: 0\n'
        'Stopped Wells (1): MENES-31\nMiscommunication Wells (0): None\n'
        '(22-Dec-2026 6 AM) to (23-Dec-2026 6 AM)\n'
        'Total Wells Tracked: 2\nRunning: 1\nStopped: 1\nMiscommunication: 0\n'
        'Stopped Wells (1): MENES-31\nMiscommunication Wells (0): None\n', encoding='utf-8')
    t0, t1 = pd.Timestamp('2026-12-21 06:00'), pd.Timestamp('2026-12-23 06:00')
    results = [
        {'well':'MENES-31','key':'MENES31','state_end':'Unknown','down_min':0,'down_h':0,'down_pct':0,'calc_down_pct':0,'events':[],'notes':[]},
        {'well':'NU-16','key':'NU16','state_end':'Unknown','down_min':60,'down_h':1,'down_pct':2.083,'calc_down_pct':2.083,'events':[],'notes':[]},
    ]
    apply_md_events(str(md_path), results, t0, t1)
    assert results[1]['down_pct'] == 0
    assert results[1]['uptime_h'] == 48


def test_whatsapp_restart_then_stop_subtracts_running_interval_across_midnight():
    from tool.daily_summary import _whatsapp_running_intervals, _subtract_running_intervals
    md = """## December 26, 2026

[10:54 PM] **You:** BERENICE-17 | ESP
The well has restarted twice before being stopped again.

[11:47 PM] **You:**
> _The well has restarted twice before being stopped again._
* The well has restarted again.

## December 27, 2026

[12:45 AM] **You:**
> _The well has restarted again._
* The well stopped again.
"""
    t0 = pd.Timestamp("2026-12-26 06:00")
    t1 = pd.Timestamp("2026-12-28 06:00")
    runs = _whatsapp_running_intervals(md, t0, t1)
    assert len(runs) == 1
    assert runs[0]["key"] == "BERENICE17"
    assert runs[0]["start"] == pd.Timestamp("2026-12-26 23:47")
    assert runs[0]["end"] == pd.Timestamp("2026-12-27 00:45")
    daily = [{
        "well": "BERENICE-17", "key": "BERENICE17",
        "start": pd.Timestamp("2026-12-26 06:00"),
        "end": pd.Timestamp("2026-12-27 06:00"),
        "source": "Weekly MD", "evidence": "Stopped Wells daily list",
    }]
    down = _subtract_running_intervals(daily, runs)
    total = sum((e["end"] - e["start"]).total_seconds() for e in down)
    assert total == 23 * 3600 + 2 * 60


def test_daily_fleet_inference_allows_partial_foreSite_well_list(tmp_path):
    from tool.daily_summary import apply_md_events
    md_path = tmp_path / "weekly.md"
    md_path.write_text(
        "(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\n"
        "Total Wells Tracked: 31\nRunning: 27\nStopped: 3\nMiscommunication: 1\n"
        "Stopped Wells (3):\n- BERENICE-17, NU-17, MENES-31\n"
        "Miscommunication Wells (1):\n* LITHUM-01X\n",
        encoding="utf-8",
    )
    t0, t1 = pd.Timestamp("2026-12-21 06:00"), pd.Timestamp("2026-12-22 06:00")
    results = [
        {"well": "MENES-31", "key": "MENES31", "state_end": "Unknown", "down_min": 0,
         "down_h": 0, "down_pct": 0, "calc_down_pct": 0, "events": [], "notes": []},
        {"well": "NU-16", "key": "NU16", "state_end": "Unknown", "down_min": 60,
         "down_h": 1, "down_pct": 4.1667, "calc_down_pct": 4.1667, "events": [], "notes": []},
    ]
    apply_md_events(str(md_path), results, t0, t1)
    assert results[0]["down_pct"] == 100
    assert results[1]["down_pct"] == 0
    assert results[1]["uptime_h"] == 24


def test_daily_status_does_not_overwrite_foresite_when_whatsapp_proves_interruption(tmp_path):
    from tool.daily_summary import apply_md_events
    md_path = tmp_path / "weekly.md"
    md_path.write_text(
        "## December 26, 2026\\n"
        "[10:54 PM] **You:** BERENICE-17 | ESP\\n"
        "The well has restarted twice before being stopped again.\\n"
        "[11:47 PM] **You:**\\n"
        "> _The well has restarted twice before being stopped again._\\n"
        "* The well has restarted again.\\n"
        "## December 27, 2026\\n"
        "[12:45 AM] **You:**\\n"
        "> _The well has restarted again._\\n"
        "* The well stopped again.\\n"
        "(26-Dec-2026 6 AM) to (27-Dec-2026 6 AM)\\n"
        "Total Wells Tracked: 31\\nRunning: 27\\nStopped: 3\\nMiscommunication: 1\\n"
        "Stopped Wells (3): BERENICE-17, NU-17, MENES-31\\n"
        "Miscommunication Wells (1): LITHUM-01X\\n",
        encoding="utf-8",
    )
    t0, t1 = pd.Timestamp("2026-12-21 06:00"), pd.Timestamp("2026-12-28 06:00")
    results = [{
        "well": "BERENICE-17", "key": "BERENICE17", "state_end": "Stopped",
        "down_min": 164.64 * 60, "down_h": 164.64, "down_pct": 98.0,
        "calc_down_pct": 98.0, "uptime_h": 3.36, "unknown_h": 0.0,
        "events": [], "notes": [], "mode": "ForeSite",
    }]
    applied, conflicts = apply_md_events(str(md_path), results, t0, t1)
    assert applied == []
    assert results[0]["down_pct"] == 98.0
    assert results[0]["down_h"] == 164.64
    assert any(c["well"] == "BERENICE-17" and "ForeSite-calculated downtime was retained" in c["review"]
               for c in conflicts)


def test_partial_daily_stopped_status_does_not_replace_weekly_foresite_downtime(tmp_path):
    from tool.daily_summary import apply_md_events
    md_path = tmp_path / "weekly.md"
    md_path.write_text(
        "(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\n"
        "Total Wells Tracked: 3\nRunning: 2\nStopped: 1\nMiscommunication: 0\n"
        "Stopped Wells (1): PTAH-29ST\nMiscommunication Wells (0): None\n",
        encoding="utf-8",
    )
    t0, t1 = pd.Timestamp("2026-12-21 06:00"), pd.Timestamp("2026-12-28 06:00")
    results = [{
        "well": "PTAH-29ST", "key": "PTAH29ST", "state_end": "Running",
        "down_min": 3.36 * 60, "down_h": 3.36, "down_pct": 2.0,
        "calc_down_pct": 2.0, "uptime_h": 164.64, "unknown_h": 0.0,
        "events": [], "notes": [], "mode": "ForeSite",
    }]
    applied, conflicts = apply_md_events(str(md_path), results, t0, t1)
    assert applied == []
    assert results[0]["down_pct"] == 2.0
    assert results[0]["down_h"] == 3.36
    assert any(c["well"] == "PTAH-29ST" and "ForeSite-calculated downtime was retained" in c["review"]
               for c in conflicts)



def test_whatsapp_restart_parser_ignores_historical_restart_narrative(tmp_path):
    from tool.daily_summary import _whatsapp_running_intervals

    content = """## December 26, 2026
[10:54 PM] **You:** BERENICE-17 | ESP
The well has restarted twice before being stopped again.

[11:47 PM] **You:**
> _The well has restarted twice before being stopped again._
* The well has restarted again.

## December 27, 2026
[12:45 AM] **You:**
> _The well has restarted again._
* The well stopped again.
"""
    t0 = pd.Timestamp("2026-12-21 06:00")
    t1 = pd.Timestamp("2026-12-28 06:00")
    runs = _whatsapp_running_intervals(content, t0, t1)

    assert len(runs) == 1
    assert runs[0]["well"] == "BERENICE-17"
    assert runs[0]["start"] == pd.Timestamp("2026-12-26 23:47")
    assert runs[0]["end"] == pd.Timestamp("2026-12-27 00:45")
    assert (runs[0]["end"] - runs[0]["start"]).total_seconds() == 58 * 60


def test_daily_summary_reasons_and_whatsapp_messages_do_not_break_fleet_reconciliation(tmp_path):
    from tool.daily_summary import apply_md_events

    md_path = tmp_path / "weekly.md"
    md_path.write_text(
        "(21-Dec-2026 6 AM) to (22-Dec-2026 6 AM)\\n"
        "Total Wells Tracked: 31\\nRunning: 27\\nStopped: 3\\nMiscommunication: 1\\n"
        "Stopped Wells (3):\\n- BERENICE-17, NU-17, MENES-31\\n"
        "Miscommunication Wells (1):\\n* Lithum-1X\\n"
        "[12/22/26, 10:08:49 AM] You: follow-up message mentioning NU-16\\n"
        "(22-Dec-2026 6 AM) to (23-Dec-2026 6 AM)\\n"
        "Total Wells Tracked: 31\\nRunning: 27\\nStopped: 3\\nMiscommunication: 1\\n"
        "Stopped Wells (3):\\n- BERENICE-17, NU-17 (Waiting for commissioning), MENES-31 (Intermittent well)\\n"
        "Miscommunication Wells (1):\\n* Lithum-1X\\n"
        "[12/23/26, 10:08:49 AM] You: another follow-up mentioning BERENICE-22\\n",
        encoding="utf-8",
    )
    t0, t1 = pd.Timestamp("2026-12-21 06:00"), pd.Timestamp("2026-12-23 06:00")
    results = [
        {"well": "MENES-31", "key": "MENES31", "state_end": "Unknown", "down_min": 0,
         "down_h": 0, "down_pct": 0, "calc_down_pct": 0, "events": [], "notes": []},
        {"well": "NU-17", "key": "NU17", "state_end": "Unknown", "down_min": 0,
         "down_h": 0, "down_pct": 0, "calc_down_pct": 0, "events": [], "notes": []},
        {"well": "NU-16", "key": "NU16", "state_end": "Unknown", "down_min": 60,
         "down_h": 1, "down_pct": 2.0833, "calc_down_pct": 2.0833, "events": [], "notes": []},
    ]
    apply_md_events(str(md_path), results, t0, t1)
    by_well = {r["well"]: r for r in results}
    assert by_well["MENES-31"]["down_pct"] == 100
    assert by_well["NU-17"]["down_pct"] == 100
    assert by_well["NU-16"]["down_pct"] == 0
    assert by_well["NU-16"]["uptime_h"] == 48
