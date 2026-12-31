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
