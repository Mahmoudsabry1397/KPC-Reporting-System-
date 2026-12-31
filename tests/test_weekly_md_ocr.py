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
