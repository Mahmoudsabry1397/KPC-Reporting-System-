"""Extract downtime evidence from a Weekly Markdown export and its screenshots.

Supported image forms: Markdown ![alt](relative/path), HTML <img src>, and
base64 data URIs. OCR requires the Tesseract binary (packages.txt) and pytesseract.
Daily 6 AM-to-6 AM stopped-well lists are treated as full-day evidence; explicit
Shutdown Events table rows take precedence and adjacent intervals are merged.
"""
from __future__ import annotations
import base64, html, os, re, tempfile
from pathlib import Path
import pandas as pd
from .config import wkey

IMG_MD = re.compile(r'!\[[^\]]*\]\(([^)]+)\)')
IMG_HTML = re.compile(r'<img\b[^>]*?src=["\']([^"\']+)["\']', re.I)
DATA_URI = re.compile(r'data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\r\n]+)', re.I)
DATE = r'(?:\d{1,2}[-/]\w{3}[-/]\d{2,4}|\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})'
TIME = r'(?:\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?|\d{1,2}\s*(?:AM|PM))'

def _dt(v):
    x = pd.to_datetime(v, errors='coerce', dayfirst=True)
    return None if pd.isna(x) else pd.Timestamp(x)

def _image_paths(md_path, content):
    base = Path(md_path).parent
    seen = set()
    for uri in IMG_MD.findall(content) + IMG_HTML.findall(content):
        uri = html.unescape(uri.strip().strip('<>'))
        if uri.startswith(('http://','https://','data:')): continue
        p = (base / uri.split('#')[0].split('?')[0]).resolve()
        if p.is_file() and p.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.bmp') and str(p) not in seen:
            seen.add(str(p)); yield str(p)
    # Common export convention: assets stored beside the MD in an attachments/media folder.
    for folder in (base/'assets', base/'media', base/'images', base/'attachments'):
        if folder.is_dir():
            for p in sorted(folder.rglob('*')):
                if p.is_file() and p.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.bmp') and str(p) not in seen:
                    seen.add(str(p)); yield str(p)

def _ocr_lines(path):
    try:
        from PIL import Image, ImageOps, ImageEnhance
        import pytesseract
        im = Image.open(path).convert('RGB')
        # Enlarge compact WhatsApp screenshots before OCR.
        if im.width < 1500:
            scale = min(3.0, 1500 / max(im.width, 1))
            im = im.resize((int(im.width*scale), int(im.height*scale)))
        im = ImageOps.grayscale(im)
        im = ImageEnhance.Contrast(im).enhance(1.7)
        data = pytesseract.image_to_data(im, config='--oem 3 --psm 6', output_type=pytesseract.Output.DICT)
        words=[]
        for i, txt in enumerate(data['text']):
            txt=(txt or '').strip()
            if txt and int(data['conf'][i]) >= 15:
                words.append((int(data['top'][i]), int(data['left'][i]), txt))
        rows=[]
        for y,x,txt in sorted(words):
            hit=next((r for r in rows if abs(r[0]-y)<=12),None)
            if hit is None: rows.append([y,[(x,txt)]])
            else: hit[1].append((x,txt))
        return [' '.join(t for _,t in sorted(items)) for _,items in rows]
    except Exception as e:
        return [f'__OCR_ERROR__ {e}']

def _parse_event_line(line, source, window_end=None):
    """Parse one OCR shutdown row, including open-ended 'Till Now' rows."""
    s = re.sub(r'\s+', ' ', line).strip(' |\t')
    # Well name is the text before the first date/time token.
    first = re.search(r'(' + DATE + r'\s+' + TIME + r')', s, re.I)
    if not first:
        return None
    well = s[:first.start()].strip(' -|,:;')
    # Remove table headings / OCR noise and retain a conservative well-name shape.
    well = re.sub(r'\s+', ' ', well)
    if not re.fullmatch(r'[A-Z][A-Z0-9 _-]{1,30}', well, re.I):
        return None
    a = _dt(first.group(1))
    tail = s[first.end():]
    second = re.search(r'(' + DATE + r'\s+' + TIME + r')', tail, re.I)
    if second:
        b = _dt(second.group(1))
    elif re.search(r'\b(till\s*now|until\s*now|ongoing|still\s*stopped|not\s*restarted)\b', tail, re.I):
        b = _dt(window_end) if window_end is not None else None
    else:
        return None
    if a is None or b is None or b <= a:
        return None
    return {'well': well, 'key': wkey(well), 'start': a, 'end': b,
            'source': source, 'evidence': s,
            'event_type': 'explicit_shutdown'}

def _events_from_ocr(lines, source, window_end=None):
    out=[]; in_shutdown=False
    for line in lines:
        low=line.lower()
        if 'shutdown event' in low or ('well' in low and 'from' in low and 'to' in low): in_shutdown=True
        if in_shutdown:
            e=_parse_event_line(line,source,window_end)
            if e: out.append(e)
            if out and any(x in low for x in ('sensor data','power parameter','surface parameter','miscommunication wells')): in_shutdown=False
    return out

def _daily_text_events(content, t0, t1):
    # Parse each daily report independently; text exports often interleave messages.
    out=[]
    starts=list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)',content,re.I))
    for i,bm in enumerate(starts):
        block=content[bm.end():starts[i+1].start() if i+1<len(starts) else len(content)]
        a,b=_dt(bm.group(1)),_dt(bm.group(2))
        if a is None or b is None or b<=a: continue
        sm=re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)',block,re.I|re.S)
        if not sm: continue
        names=[]
        for line in sm.group(1).splitlines():
            line=line.strip(' -*•\t')
            if not line: continue
            names.extend(x.strip() for x in re.split(r',|;|\band\b',line,flags=re.I) if x.strip())
        for well in names:
            well=re.sub(r'\s+',' ',well).strip(' -•')
            # Daily summaries may append an operational reason in parentheses.
            well=re.sub(r'\s*\([^)]*\)\s*
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]


def _whatsapp_running_intervals(content, t0, t1):
    """Extract explicitly timestamped restart-to-stop intervals from WhatsApp MD."""
    headings = list(re.finditer(r'^##\s+(.+?)\s*$', content, re.M))
    header = re.compile(r'^\[(\d{1,2}:\d{2}\s*[AP]M)\]\s*(.*)$', re.M)
    messages = []
    for i, heading in enumerate(headings):
        try:
            day = pd.Timestamp(pd.to_datetime(heading.group(1), errors='raise')).normalize()
        except Exception:
            continue
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        section = content[heading.end():section_end]
        matches = list(header.finditer(section))
        for j, match in enumerate(matches):
            try:
                ts = pd.Timestamp(pd.to_datetime(f"{day.date()} {match.group(1)}", errors='raise'))
            except Exception:
                continue
            message_end = matches[j + 1].start() if j + 1 < len(matches) else len(section)
            messages.append((ts, section[match.start():message_end]))
    messages.sort(key=lambda item: item[0])
    active_well, opened, runs = None, {}, []
    for ts, body in messages:
        named = re.findall(r'\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+){1,4})\s*\|\s*(?:ESP|RRL|SRP|NF)\b', body, re.I)
        if named:
            active_well = named[-1]
        if not active_well:
            continue
        key = wkey(active_well)
        # Ignore quoted historical text: WhatsApp exports repeat quoted messages
        # inside replies, but only the newly authored lines define this transition.
        state_text = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
        restarted = bool(re.search(r'^\s*[*•-]?\s*(?:the\s+)?well\s+(?:has\s+)?restarted(?:\s+again)?[.!]?\s*$|^\s*[*•-]?\s*returned\s+to\s+running\s+status[.!]?\s*$|^\s*[*•-]?\s*the\s+well\s+is\s+back\s+to\s+run(?:ning)?\b.*$', state_text, re.I | re.M))
        stopped = bool(re.search(r'\b(?:the\s+)?well\s+(?:has\s+)?stopped\s+again\b|\bwell\s+has\s+stopped\b', state_text, re.I))
        if restarted and not stopped:
            opened[key] = (active_well, ts)
        elif stopped and key in opened:
            well, start = opened.pop(key)
            a, b = max(start, t0), min(ts, t1)
            if b > a:
                runs.append({'well': well, 'key': key, 'start': a, 'end': b,
                    'source': 'Weekly MD WhatsApp restart/stop messages',
                    'evidence': f'Explicit restart at {start:%d-%b-%Y %H:%M}; stopped again at {ts:%d-%b-%Y %H:%M}.',
                    'event_type': 'reported_running_interval'})
    return runs


def _subtract_running_intervals(events, runs):
    """Remove explicitly reported running periods from daily stopped windows."""
    by_key = {}
    for run in runs:
        by_key.setdefault(run['key'], []).append(run)
    output = []
    for event in events:
        pieces = [(event['start'], event['end'])]
        for run in by_key.get(event['key'], []):
            remaining = []
            for a, b in pieces:
                if run['end'] <= a or run['start'] >= b:
                    remaining.append((a, b))
                else:
                    if run['start'] > a:
                        remaining.append((a, run['start']))
                    if run['end'] < b:
                        remaining.append((run['end'], b))
            pieces = remaining
        for a, b in pieces:
            if b > a:
                output.append({**event, 'start': a, 'end': b,
                    'evidence': event['evidence'] + ' Explicit WhatsApp running interval excluded.'})
    return output

def load_md_events(path, t0, t1, log_fn=None):
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    status_events = _daily_text_events(content, t0, t1)
    status_events = _subtract_running_intervals(status_events, _whatsapp_running_intervals(content, t0, t1))
    images = list(_image_paths(path, content))
    explicit_events = []
    if log_fn:
        log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines = _ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn:
                log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found = _events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}', t1)
        explicit_events.extend(found)
        if log_fn:
            log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')

    # Explicit OCR rows supersede the daily status fallback only for the
    # particular 6AM-to-6AM report window they belong to. The previous
    # well-level exclusion discarded every other day's status for that well,
    # which could turn a full-week shutdown into only 89% downtime.
    def same_daily_window(status, explicit):
        a = pd.Timestamp(status['start'])
        b = pd.Timestamp(status['end'])
        # Daily report windows are 06:00 to 06:00; anchor to the status window.
        return (explicit['start'] < b and explicit['end'] > a)
    fallback_events = [
        e for e in status_events
        if not any(x['key'] == e['key'] and same_daily_window(e, x)
                   for x in explicit_events)
    ]
    if log_fn and explicit_events:
        log_fn(f'Explicit shutdown rows superseded daily status fallback only in overlapping daily window(s); retained non-overlapping daily status evidence.')

    clean = []
    for e in explicit_events + fallback_events:
        a = max(pd.Timestamp(e['start']), t0)
        b = min(pd.Timestamp(e['end']), t1)
        if b > a:
            clean.append({**e, 'start': a, 'end': b})
    clean.sort(key=lambda z: (z['key'], z['start']))
    merged = []
    for e in clean:
        if merged and merged[-1]['key'] == e['key'] and e['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent evidence'
        else:
            merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events = load_md_events(path, t0, t1, log_fn)
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    reported_runs = _whatsapp_running_intervals(content, t0, t1)

    # Daily Stopped Wells lists provide coarse daily status, not precise event
    # boundaries. Apply them as downtime only when they cover the complete
    # reporting window (e.g. a well listed as stopped in every daily summary).
    # For partial-week appearances, retain the independently calculated
    # ForeSite downtime and expose a reconciliation conflict instead of
    # converting one daily status snapshot into 24 hours of downtime.
    status_by_key = {}
    for event in events:
        if event.get('source') == 'Weekly MD - Daily Surveillance Summary text':
            status_by_key.setdefault(event['key'], []).append(event)

    expected_seconds = max((t1 - t0).total_seconds(), 1)
    held_status_keys = set()
    for key, items in status_by_key.items():
        intervals = sorted((pd.Timestamp(e['start']), pd.Timestamp(e['end'])) for e in items)
        covered = 0.0
        cursor = None
        for a, b in intervals:
            if cursor is None or a > cursor:
                covered += max(0.0, (b - a).total_seconds())
                cursor = b
            elif b > cursor:
                covered += (b - cursor).total_seconds()
                cursor = b
        if covered < expected_seconds - 60:
            held_status_keys.add(key)

    held_events = [e for e in events
                   if e['key'] in held_status_keys
                   and e.get('source') == 'Weekly MD - Daily Surveillance Summary text']
    events_to_apply = [e for e in events if e not in held_events]
    applied, conflicts = _apply_events(events_to_apply, results, t0, t1)
    for r in results:
        if r['key'] in held_status_keys:
            held = [e for e in held_events if e['key'] == r['key']]
            estimated = sum((e['end'] - e['start']).total_seconds() for e in held)
            conflicts.append({
                'well': r['well'],
                'daily_pct': estimated / expected_seconds * 100,
                'foresite_pct': r.get('calc_down_pct', r.get('down_pct')),
                'review': ('Daily status lists this well as stopped for only part of the reporting '
                           'window. The daily snapshot does not establish exact stop/restart '
                           'boundaries for the remaining period; ForeSite-calculated downtime '
                           'was retained instead of treating the entire daily window as a '
                           'verified shutdown event.')
            })
            r['notes'] = list(r.get('notes', [])) + [
                'Partial-week Daily Stopped Wells status is retained as supporting evidence only. '
                'ForeSite-calculated downtime was retained pending exact Shutdown Events timestamps.'
            ]

    # When a daily summary gives a complete, internally consistent fleet count
    # (tracked = running + stopped + miscommunication), the known well list can
    # resolve wells not individually named under Stopped/Miscommunication as
    # running. Apply this only when the tracked count matches the supplied
    # master well set and the well is running in EVERY daily report in-window.
    blocks = list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)', content, re.I))
    if blocks and len(results) > 0:
        running_windows = {r['key']: [] for r in results}
        valid_windows = 0
        for i, bm in enumerate(blocks):
            a, b = _dt(bm.group(1)), _dt(bm.group(2))
            if a is None or b is None or b <= a or b <= t0 or a >= t1:
                continue
            block = content[bm.end():blocks[i+1].start() if i+1 < len(blocks) else len(content)]
            def count(label):
                m = re.search(rf'^{label}\s*:\s*(\d+)', block, re.I | re.M)
                return int(m.group(1)) if m else None
            tracked, running, stopped, comm = (count('Total Wells Tracked'), count('Running'), count('Stopped'), count('Miscommunication'))
            if None in (tracked, running, stopped, comm) or tracked != running + stopped + comm:
                continue
            sm = re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)', block, re.I | re.S)
            # Stop at the next WhatsApp message header; don't absorb the conversation as well names.
            mm = re.search(r'Miscommunication\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?=^\s*\[\d{1,2}/\d{1,2}/\d{2,4},|\Z)', block, re.I | re.S | re.M)
            def names(m):
                if not m: return set()
                found = set()
                for line in m.group(1).splitlines():
                    for item in re.split(r',|;|\band\b', line, flags=re.I):
                        name = item.strip(' -*•\t')
                        name = re.sub(r'\s*\([^)]*\)\s*
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
,'',well).strip()
            if well and re.match(r'^[A-Z][A-Z0-9 -]{1,30}
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]


def _whatsapp_running_intervals(content, t0, t1):
    """Extract explicitly timestamped restart-to-stop intervals from WhatsApp MD."""
    headings = list(re.finditer(r'^##\s+(.+?)\s*$', content, re.M))
    header = re.compile(r'^\[(\d{1,2}:\d{2}\s*[AP]M)\]\s*(.*)$', re.M)
    messages = []
    for i, heading in enumerate(headings):
        try:
            day = pd.Timestamp(pd.to_datetime(heading.group(1), errors='raise')).normalize()
        except Exception:
            continue
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        section = content[heading.end():section_end]
        matches = list(header.finditer(section))
        for j, match in enumerate(matches):
            try:
                ts = pd.Timestamp(pd.to_datetime(f"{day.date()} {match.group(1)}", errors='raise'))
            except Exception:
                continue
            message_end = matches[j + 1].start() if j + 1 < len(matches) else len(section)
            messages.append((ts, section[match.start():message_end]))
    messages.sort(key=lambda item: item[0])
    active_well, opened, runs = None, {}, []
    for ts, body in messages:
        named = re.findall(r'\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+){1,4})\s*\|\s*(?:ESP|RRL|SRP|NF)\b', body, re.I)
        if named:
            active_well = named[-1]
        if not active_well:
            continue
        key = wkey(active_well)
        # Ignore quoted historical text: WhatsApp exports repeat quoted messages
        # inside replies, but only the newly authored lines define this transition.
        state_text = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
        restarted = bool(re.search(r'^\s*[*•-]?\s*(?:the\s+)?well\s+(?:has\s+)?restarted(?:\s+again)?[.!]?\s*$|^\s*[*•-]?\s*returned\s+to\s+running\s+status[.!]?\s*$|^\s*[*•-]?\s*the\s+well\s+is\s+back\s+to\s+run(?:ning)?\b.*$', state_text, re.I | re.M))
        stopped = bool(re.search(r'\b(?:the\s+)?well\s+(?:has\s+)?stopped\s+again\b|\bwell\s+has\s+stopped\b', state_text, re.I))
        if restarted and not stopped:
            opened[key] = (active_well, ts)
        elif stopped and key in opened:
            well, start = opened.pop(key)
            a, b = max(start, t0), min(ts, t1)
            if b > a:
                runs.append({'well': well, 'key': key, 'start': a, 'end': b,
                    'source': 'Weekly MD WhatsApp restart/stop messages',
                    'evidence': f'Explicit restart at {start:%d-%b-%Y %H:%M}; stopped again at {ts:%d-%b-%Y %H:%M}.',
                    'event_type': 'reported_running_interval'})
    return runs


def _subtract_running_intervals(events, runs):
    """Remove explicitly reported running periods from daily stopped windows."""
    by_key = {}
    for run in runs:
        by_key.setdefault(run['key'], []).append(run)
    output = []
    for event in events:
        pieces = [(event['start'], event['end'])]
        for run in by_key.get(event['key'], []):
            remaining = []
            for a, b in pieces:
                if run['end'] <= a or run['start'] >= b:
                    remaining.append((a, b))
                else:
                    if run['start'] > a:
                        remaining.append((a, run['start']))
                    if run['end'] < b:
                        remaining.append((run['end'], b))
            pieces = remaining
        for a, b in pieces:
            if b > a:
                output.append({**event, 'start': a, 'end': b,
                    'evidence': event['evidence'] + ' Explicit WhatsApp running interval excluded.'})
    return output

def load_md_events(path, t0, t1, log_fn=None):
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    status_events = _daily_text_events(content, t0, t1)
    status_events = _subtract_running_intervals(status_events, _whatsapp_running_intervals(content, t0, t1))
    images = list(_image_paths(path, content))
    explicit_events = []
    if log_fn:
        log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines = _ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn:
                log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found = _events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}', t1)
        explicit_events.extend(found)
        if log_fn:
            log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')

    # Explicit OCR rows supersede the daily status fallback only for the
    # particular 6AM-to-6AM report window they belong to. The previous
    # well-level exclusion discarded every other day's status for that well,
    # which could turn a full-week shutdown into only 89% downtime.
    def same_daily_window(status, explicit):
        a = pd.Timestamp(status['start'])
        b = pd.Timestamp(status['end'])
        # Daily report windows are 06:00 to 06:00; anchor to the status window.
        return (explicit['start'] < b and explicit['end'] > a)
    fallback_events = [
        e for e in status_events
        if not any(x['key'] == e['key'] and same_daily_window(e, x)
                   for x in explicit_events)
    ]
    if log_fn and explicit_events:
        log_fn(f'Explicit shutdown rows superseded daily status fallback only in overlapping daily window(s); retained non-overlapping daily status evidence.')

    clean = []
    for e in explicit_events + fallback_events:
        a = max(pd.Timestamp(e['start']), t0)
        b = min(pd.Timestamp(e['end']), t1)
        if b > a:
            clean.append({**e, 'start': a, 'end': b})
    clean.sort(key=lambda z: (z['key'], z['start']))
    merged = []
    for e in clean:
        if merged and merged[-1]['key'] == e['key'] and e['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent evidence'
        else:
            merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events = load_md_events(path, t0, t1, log_fn)
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    reported_runs = _whatsapp_running_intervals(content, t0, t1)

    # Daily Stopped Wells lists provide coarse daily status, not precise event
    # boundaries. Apply them as downtime only when they cover the complete
    # reporting window (e.g. a well listed as stopped in every daily summary).
    # For partial-week appearances, retain the independently calculated
    # ForeSite downtime and expose a reconciliation conflict instead of
    # converting one daily status snapshot into 24 hours of downtime.
    status_by_key = {}
    for event in events:
        if event.get('source') == 'Weekly MD - Daily Surveillance Summary text':
            status_by_key.setdefault(event['key'], []).append(event)

    expected_seconds = max((t1 - t0).total_seconds(), 1)
    held_status_keys = set()
    for key, items in status_by_key.items():
        intervals = sorted((pd.Timestamp(e['start']), pd.Timestamp(e['end'])) for e in items)
        covered = 0.0
        cursor = None
        for a, b in intervals:
            if cursor is None or a > cursor:
                covered += max(0.0, (b - a).total_seconds())
                cursor = b
            elif b > cursor:
                covered += (b - cursor).total_seconds()
                cursor = b
        if covered < expected_seconds - 60:
            held_status_keys.add(key)

    held_events = [e for e in events
                   if e['key'] in held_status_keys
                   and e.get('source') == 'Weekly MD - Daily Surveillance Summary text']
    events_to_apply = [e for e in events if e not in held_events]
    applied, conflicts = _apply_events(events_to_apply, results, t0, t1)
    for r in results:
        if r['key'] in held_status_keys:
            held = [e for e in held_events if e['key'] == r['key']]
            estimated = sum((e['end'] - e['start']).total_seconds() for e in held)
            conflicts.append({
                'well': r['well'],
                'daily_pct': estimated / expected_seconds * 100,
                'foresite_pct': r.get('calc_down_pct', r.get('down_pct')),
                'review': ('Daily status lists this well as stopped for only part of the reporting '
                           'window. The daily snapshot does not establish exact stop/restart '
                           'boundaries for the remaining period; ForeSite-calculated downtime '
                           'was retained instead of treating the entire daily window as a '
                           'verified shutdown event.')
            })
            r['notes'] = list(r.get('notes', [])) + [
                'Partial-week Daily Stopped Wells status is retained as supporting evidence only. '
                'ForeSite-calculated downtime was retained pending exact Shutdown Events timestamps.'
            ]

    # When a daily summary gives a complete, internally consistent fleet count
    # (tracked = running + stopped + miscommunication), the known well list can
    # resolve wells not individually named under Stopped/Miscommunication as
    # running. Apply this only when the tracked count matches the supplied
    # master well set and the well is running in EVERY daily report in-window.
    blocks = list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)', content, re.I))
    if blocks and len(results) > 0:
        running_windows = {r['key']: [] for r in results}
        valid_windows = 0
        for i, bm in enumerate(blocks):
            a, b = _dt(bm.group(1)), _dt(bm.group(2))
            if a is None or b is None or b <= a or b <= t0 or a >= t1:
                continue
            block = content[bm.end():blocks[i+1].start() if i+1 < len(blocks) else len(content)]
            def count(label):
                m = re.search(rf'^{label}\s*:\s*(\d+)', block, re.I | re.M)
                return int(m.group(1)) if m else None
            tracked, running, stopped, comm = (count('Total Wells Tracked'), count('Running'), count('Stopped'), count('Miscommunication'))
            if None in (tracked, running, stopped, comm) or tracked != running + stopped + comm:
                continue
            sm = re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)', block, re.I | re.S)
            mm = re.search(r'Miscommunication\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:$)', block, re.I | re.S)
            def names(m):
                if not m: return set()
                found = set()
                for line in m.group(1).splitlines():
                    for item in re.split(r',|;|\band\b', line, flags=re.I):
                        name = item.strip(' -*•\t')
                        if name and name.lower() not in {'none', 'no wells', 'n/a', 'na'}:
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
,well,re.I):
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]


def _whatsapp_running_intervals(content, t0, t1):
    """Extract explicitly timestamped restart-to-stop intervals from WhatsApp MD."""
    headings = list(re.finditer(r'^##\s+(.+?)\s*$', content, re.M))
    header = re.compile(r'^\[(\d{1,2}:\d{2}\s*[AP]M)\]\s*(.*)$', re.M)
    messages = []
    for i, heading in enumerate(headings):
        try:
            day = pd.Timestamp(pd.to_datetime(heading.group(1), errors='raise')).normalize()
        except Exception:
            continue
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        section = content[heading.end():section_end]
        matches = list(header.finditer(section))
        for j, match in enumerate(matches):
            try:
                ts = pd.Timestamp(pd.to_datetime(f"{day.date()} {match.group(1)}", errors='raise'))
            except Exception:
                continue
            message_end = matches[j + 1].start() if j + 1 < len(matches) else len(section)
            messages.append((ts, section[match.start():message_end]))
    messages.sort(key=lambda item: item[0])
    active_well, opened, runs = None, {}, []
    for ts, body in messages:
        named = re.findall(r'\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+){1,4})\s*\|\s*(?:ESP|RRL|SRP|NF)\b', body, re.I)
        if named:
            active_well = named[-1]
        if not active_well:
            continue
        key = wkey(active_well)
        # Ignore quoted historical text: WhatsApp exports repeat quoted messages
        # inside replies, but only the newly authored lines define this transition.
        state_text = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
        restarted = bool(re.search(r'^\s*[*•-]?\s*(?:the\s+)?well\s+(?:has\s+)?restarted(?:\s+again)?[.!]?\s*$|^\s*[*•-]?\s*returned\s+to\s+running\s+status[.!]?\s*$|^\s*[*•-]?\s*the\s+well\s+is\s+back\s+to\s+run(?:ning)?\b.*$', state_text, re.I | re.M))
        stopped = bool(re.search(r'\b(?:the\s+)?well\s+(?:has\s+)?stopped\s+again\b|\bwell\s+has\s+stopped\b', state_text, re.I))
        if restarted and not stopped:
            opened[key] = (active_well, ts)
        elif stopped and key in opened:
            well, start = opened.pop(key)
            a, b = max(start, t0), min(ts, t1)
            if b > a:
                runs.append({'well': well, 'key': key, 'start': a, 'end': b,
                    'source': 'Weekly MD WhatsApp restart/stop messages',
                    'evidence': f'Explicit restart at {start:%d-%b-%Y %H:%M}; stopped again at {ts:%d-%b-%Y %H:%M}.',
                    'event_type': 'reported_running_interval'})
    return runs


def _subtract_running_intervals(events, runs):
    """Remove explicitly reported running periods from daily stopped windows."""
    by_key = {}
    for run in runs:
        by_key.setdefault(run['key'], []).append(run)
    output = []
    for event in events:
        pieces = [(event['start'], event['end'])]
        for run in by_key.get(event['key'], []):
            remaining = []
            for a, b in pieces:
                if run['end'] <= a or run['start'] >= b:
                    remaining.append((a, b))
                else:
                    if run['start'] > a:
                        remaining.append((a, run['start']))
                    if run['end'] < b:
                        remaining.append((run['end'], b))
            pieces = remaining
        for a, b in pieces:
            if b > a:
                output.append({**event, 'start': a, 'end': b,
                    'evidence': event['evidence'] + ' Explicit WhatsApp running interval excluded.'})
    return output

def load_md_events(path, t0, t1, log_fn=None):
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    status_events = _daily_text_events(content, t0, t1)
    status_events = _subtract_running_intervals(status_events, _whatsapp_running_intervals(content, t0, t1))
    images = list(_image_paths(path, content))
    explicit_events = []
    if log_fn:
        log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines = _ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn:
                log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found = _events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}', t1)
        explicit_events.extend(found)
        if log_fn:
            log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')

    # Explicit OCR rows supersede the daily status fallback only for the
    # particular 6AM-to-6AM report window they belong to. The previous
    # well-level exclusion discarded every other day's status for that well,
    # which could turn a full-week shutdown into only 89% downtime.
    def same_daily_window(status, explicit):
        a = pd.Timestamp(status['start'])
        b = pd.Timestamp(status['end'])
        # Daily report windows are 06:00 to 06:00; anchor to the status window.
        return (explicit['start'] < b and explicit['end'] > a)
    fallback_events = [
        e for e in status_events
        if not any(x['key'] == e['key'] and same_daily_window(e, x)
                   for x in explicit_events)
    ]
    if log_fn and explicit_events:
        log_fn(f'Explicit shutdown rows superseded daily status fallback only in overlapping daily window(s); retained non-overlapping daily status evidence.')

    clean = []
    for e in explicit_events + fallback_events:
        a = max(pd.Timestamp(e['start']), t0)
        b = min(pd.Timestamp(e['end']), t1)
        if b > a:
            clean.append({**e, 'start': a, 'end': b})
    clean.sort(key=lambda z: (z['key'], z['start']))
    merged = []
    for e in clean:
        if merged and merged[-1]['key'] == e['key'] and e['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent evidence'
        else:
            merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events = load_md_events(path, t0, t1, log_fn)
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    reported_runs = _whatsapp_running_intervals(content, t0, t1)

    # Daily Stopped Wells lists provide coarse daily status, not precise event
    # boundaries. Apply them as downtime only when they cover the complete
    # reporting window (e.g. a well listed as stopped in every daily summary).
    # For partial-week appearances, retain the independently calculated
    # ForeSite downtime and expose a reconciliation conflict instead of
    # converting one daily status snapshot into 24 hours of downtime.
    status_by_key = {}
    for event in events:
        if event.get('source') == 'Weekly MD - Daily Surveillance Summary text':
            status_by_key.setdefault(event['key'], []).append(event)

    expected_seconds = max((t1 - t0).total_seconds(), 1)
    held_status_keys = set()
    for key, items in status_by_key.items():
        intervals = sorted((pd.Timestamp(e['start']), pd.Timestamp(e['end'])) for e in items)
        covered = 0.0
        cursor = None
        for a, b in intervals:
            if cursor is None or a > cursor:
                covered += max(0.0, (b - a).total_seconds())
                cursor = b
            elif b > cursor:
                covered += (b - cursor).total_seconds()
                cursor = b
        if covered < expected_seconds - 60:
            held_status_keys.add(key)

    held_events = [e for e in events
                   if e['key'] in held_status_keys
                   and e.get('source') == 'Weekly MD - Daily Surveillance Summary text']
    events_to_apply = [e for e in events if e not in held_events]
    applied, conflicts = _apply_events(events_to_apply, results, t0, t1)
    for r in results:
        if r['key'] in held_status_keys:
            held = [e for e in held_events if e['key'] == r['key']]
            estimated = sum((e['end'] - e['start']).total_seconds() for e in held)
            conflicts.append({
                'well': r['well'],
                'daily_pct': estimated / expected_seconds * 100,
                'foresite_pct': r.get('calc_down_pct', r.get('down_pct')),
                'review': ('Daily status lists this well as stopped for only part of the reporting '
                           'window. The daily snapshot does not establish exact stop/restart '
                           'boundaries for the remaining period; ForeSite-calculated downtime '
                           'was retained instead of treating the entire daily window as a '
                           'verified shutdown event.')
            })
            r['notes'] = list(r.get('notes', [])) + [
                'Partial-week Daily Stopped Wells status is retained as supporting evidence only. '
                'ForeSite-calculated downtime was retained pending exact Shutdown Events timestamps.'
            ]

    # When a daily summary gives a complete, internally consistent fleet count
    # (tracked = running + stopped + miscommunication), the known well list can
    # resolve wells not individually named under Stopped/Miscommunication as
    # running. Apply this only when the tracked count matches the supplied
    # master well set and the well is running in EVERY daily report in-window.
    blocks = list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)', content, re.I))
    if blocks and len(results) > 0:
        running_windows = {r['key']: [] for r in results}
        valid_windows = 0
        for i, bm in enumerate(blocks):
            a, b = _dt(bm.group(1)), _dt(bm.group(2))
            if a is None or b is None or b <= a or b <= t0 or a >= t1:
                continue
            block = content[bm.end():blocks[i+1].start() if i+1 < len(blocks) else len(content)]
            def count(label):
                m = re.search(rf'^{label}\s*:\s*(\d+)', block, re.I | re.M)
                return int(m.group(1)) if m else None
            tracked, running, stopped, comm = (count('Total Wells Tracked'), count('Running'), count('Stopped'), count('Miscommunication'))
            if None in (tracked, running, stopped, comm) or tracked != running + stopped + comm:
                continue
            sm = re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)', block, re.I | re.S)
            mm = re.search(r'Miscommunication\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:$)', block, re.I | re.S)
            def names(m):
                if not m: return set()
                found = set()
                for line in m.group(1).splitlines():
                    for item in re.split(r',|;|\band\b', line, flags=re.I):
                        name = item.strip(' -*•\t')
                        if name and name.lower() not in {'none', 'no wells', 'n/a', 'na'}:
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
, '', name).strip()
                        if name and name.lower() not in {'none', 'no wells', 'n/a', 'na'}:
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
,'',well).strip()
            if well and re.match(r'^[A-Z][A-Z0-9 -]{1,30}
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]


def _whatsapp_running_intervals(content, t0, t1):
    """Extract explicitly timestamped restart-to-stop intervals from WhatsApp MD."""
    headings = list(re.finditer(r'^##\s+(.+?)\s*$', content, re.M))
    header = re.compile(r'^\[(\d{1,2}:\d{2}\s*[AP]M)\]\s*(.*)$', re.M)
    messages = []
    for i, heading in enumerate(headings):
        try:
            day = pd.Timestamp(pd.to_datetime(heading.group(1), errors='raise')).normalize()
        except Exception:
            continue
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        section = content[heading.end():section_end]
        matches = list(header.finditer(section))
        for j, match in enumerate(matches):
            try:
                ts = pd.Timestamp(pd.to_datetime(f"{day.date()} {match.group(1)}", errors='raise'))
            except Exception:
                continue
            message_end = matches[j + 1].start() if j + 1 < len(matches) else len(section)
            messages.append((ts, section[match.start():message_end]))
    messages.sort(key=lambda item: item[0])
    active_well, opened, runs = None, {}, []
    for ts, body in messages:
        named = re.findall(r'\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+){1,4})\s*\|\s*(?:ESP|RRL|SRP|NF)\b', body, re.I)
        if named:
            active_well = named[-1]
        if not active_well:
            continue
        key = wkey(active_well)
        # Ignore quoted historical text: WhatsApp exports repeat quoted messages
        # inside replies, but only the newly authored lines define this transition.
        state_text = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
        restarted = bool(re.search(r'^\s*[*•-]?\s*(?:the\s+)?well\s+(?:has\s+)?restarted(?:\s+again)?[.!]?\s*$|^\s*[*•-]?\s*returned\s+to\s+running\s+status[.!]?\s*$|^\s*[*•-]?\s*the\s+well\s+is\s+back\s+to\s+run(?:ning)?\b.*$', state_text, re.I | re.M))
        stopped = bool(re.search(r'\b(?:the\s+)?well\s+(?:has\s+)?stopped\s+again\b|\bwell\s+has\s+stopped\b', state_text, re.I))
        if restarted and not stopped:
            opened[key] = (active_well, ts)
        elif stopped and key in opened:
            well, start = opened.pop(key)
            a, b = max(start, t0), min(ts, t1)
            if b > a:
                runs.append({'well': well, 'key': key, 'start': a, 'end': b,
                    'source': 'Weekly MD WhatsApp restart/stop messages',
                    'evidence': f'Explicit restart at {start:%d-%b-%Y %H:%M}; stopped again at {ts:%d-%b-%Y %H:%M}.',
                    'event_type': 'reported_running_interval'})
    return runs


def _subtract_running_intervals(events, runs):
    """Remove explicitly reported running periods from daily stopped windows."""
    by_key = {}
    for run in runs:
        by_key.setdefault(run['key'], []).append(run)
    output = []
    for event in events:
        pieces = [(event['start'], event['end'])]
        for run in by_key.get(event['key'], []):
            remaining = []
            for a, b in pieces:
                if run['end'] <= a or run['start'] >= b:
                    remaining.append((a, b))
                else:
                    if run['start'] > a:
                        remaining.append((a, run['start']))
                    if run['end'] < b:
                        remaining.append((run['end'], b))
            pieces = remaining
        for a, b in pieces:
            if b > a:
                output.append({**event, 'start': a, 'end': b,
                    'evidence': event['evidence'] + ' Explicit WhatsApp running interval excluded.'})
    return output

def load_md_events(path, t0, t1, log_fn=None):
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    status_events = _daily_text_events(content, t0, t1)
    status_events = _subtract_running_intervals(status_events, _whatsapp_running_intervals(content, t0, t1))
    images = list(_image_paths(path, content))
    explicit_events = []
    if log_fn:
        log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines = _ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn:
                log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found = _events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}', t1)
        explicit_events.extend(found)
        if log_fn:
            log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')

    # Explicit OCR rows supersede the daily status fallback only for the
    # particular 6AM-to-6AM report window they belong to. The previous
    # well-level exclusion discarded every other day's status for that well,
    # which could turn a full-week shutdown into only 89% downtime.
    def same_daily_window(status, explicit):
        a = pd.Timestamp(status['start'])
        b = pd.Timestamp(status['end'])
        # Daily report windows are 06:00 to 06:00; anchor to the status window.
        return (explicit['start'] < b and explicit['end'] > a)
    fallback_events = [
        e for e in status_events
        if not any(x['key'] == e['key'] and same_daily_window(e, x)
                   for x in explicit_events)
    ]
    if log_fn and explicit_events:
        log_fn(f'Explicit shutdown rows superseded daily status fallback only in overlapping daily window(s); retained non-overlapping daily status evidence.')

    clean = []
    for e in explicit_events + fallback_events:
        a = max(pd.Timestamp(e['start']), t0)
        b = min(pd.Timestamp(e['end']), t1)
        if b > a:
            clean.append({**e, 'start': a, 'end': b})
    clean.sort(key=lambda z: (z['key'], z['start']))
    merged = []
    for e in clean:
        if merged and merged[-1]['key'] == e['key'] and e['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent evidence'
        else:
            merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events = load_md_events(path, t0, t1, log_fn)
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    reported_runs = _whatsapp_running_intervals(content, t0, t1)

    # Daily Stopped Wells lists provide coarse daily status, not precise event
    # boundaries. Apply them as downtime only when they cover the complete
    # reporting window (e.g. a well listed as stopped in every daily summary).
    # For partial-week appearances, retain the independently calculated
    # ForeSite downtime and expose a reconciliation conflict instead of
    # converting one daily status snapshot into 24 hours of downtime.
    status_by_key = {}
    for event in events:
        if event.get('source') == 'Weekly MD - Daily Surveillance Summary text':
            status_by_key.setdefault(event['key'], []).append(event)

    expected_seconds = max((t1 - t0).total_seconds(), 1)
    held_status_keys = set()
    for key, items in status_by_key.items():
        intervals = sorted((pd.Timestamp(e['start']), pd.Timestamp(e['end'])) for e in items)
        covered = 0.0
        cursor = None
        for a, b in intervals:
            if cursor is None or a > cursor:
                covered += max(0.0, (b - a).total_seconds())
                cursor = b
            elif b > cursor:
                covered += (b - cursor).total_seconds()
                cursor = b
        if covered < expected_seconds - 60:
            held_status_keys.add(key)

    held_events = [e for e in events
                   if e['key'] in held_status_keys
                   and e.get('source') == 'Weekly MD - Daily Surveillance Summary text']
    events_to_apply = [e for e in events if e not in held_events]
    applied, conflicts = _apply_events(events_to_apply, results, t0, t1)
    for r in results:
        if r['key'] in held_status_keys:
            held = [e for e in held_events if e['key'] == r['key']]
            estimated = sum((e['end'] - e['start']).total_seconds() for e in held)
            conflicts.append({
                'well': r['well'],
                'daily_pct': estimated / expected_seconds * 100,
                'foresite_pct': r.get('calc_down_pct', r.get('down_pct')),
                'review': ('Daily status lists this well as stopped for only part of the reporting '
                           'window. The daily snapshot does not establish exact stop/restart '
                           'boundaries for the remaining period; ForeSite-calculated downtime '
                           'was retained instead of treating the entire daily window as a '
                           'verified shutdown event.')
            })
            r['notes'] = list(r.get('notes', [])) + [
                'Partial-week Daily Stopped Wells status is retained as supporting evidence only. '
                'ForeSite-calculated downtime was retained pending exact Shutdown Events timestamps.'
            ]

    # When a daily summary gives a complete, internally consistent fleet count
    # (tracked = running + stopped + miscommunication), the known well list can
    # resolve wells not individually named under Stopped/Miscommunication as
    # running. Apply this only when the tracked count matches the supplied
    # master well set and the well is running in EVERY daily report in-window.
    blocks = list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)', content, re.I))
    if blocks and len(results) > 0:
        running_windows = {r['key']: [] for r in results}
        valid_windows = 0
        for i, bm in enumerate(blocks):
            a, b = _dt(bm.group(1)), _dt(bm.group(2))
            if a is None or b is None or b <= a or b <= t0 or a >= t1:
                continue
            block = content[bm.end():blocks[i+1].start() if i+1 < len(blocks) else len(content)]
            def count(label):
                m = re.search(rf'^{label}\s*:\s*(\d+)', block, re.I | re.M)
                return int(m.group(1)) if m else None
            tracked, running, stopped, comm = (count('Total Wells Tracked'), count('Running'), count('Stopped'), count('Miscommunication'))
            if None in (tracked, running, stopped, comm) or tracked != running + stopped + comm:
                continue
            sm = re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)', block, re.I | re.S)
            mm = re.search(r'Miscommunication\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:$)', block, re.I | re.S)
            def names(m):
                if not m: return set()
                found = set()
                for line in m.group(1).splitlines():
                    for item in re.split(r',|;|\band\b', line, flags=re.I):
                        name = item.strip(' -*•\t')
                        if name and name.lower() not in {'none', 'no wells', 'n/a', 'na'}:
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
,well,re.I):
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]


def _whatsapp_running_intervals(content, t0, t1):
    """Extract explicitly timestamped restart-to-stop intervals from WhatsApp MD."""
    headings = list(re.finditer(r'^##\s+(.+?)\s*$', content, re.M))
    header = re.compile(r'^\[(\d{1,2}:\d{2}\s*[AP]M)\]\s*(.*)$', re.M)
    messages = []
    for i, heading in enumerate(headings):
        try:
            day = pd.Timestamp(pd.to_datetime(heading.group(1), errors='raise')).normalize()
        except Exception:
            continue
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        section = content[heading.end():section_end]
        matches = list(header.finditer(section))
        for j, match in enumerate(matches):
            try:
                ts = pd.Timestamp(pd.to_datetime(f"{day.date()} {match.group(1)}", errors='raise'))
            except Exception:
                continue
            message_end = matches[j + 1].start() if j + 1 < len(matches) else len(section)
            messages.append((ts, section[match.start():message_end]))
    messages.sort(key=lambda item: item[0])
    active_well, opened, runs = None, {}, []
    for ts, body in messages:
        named = re.findall(r'\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+){1,4})\s*\|\s*(?:ESP|RRL|SRP|NF)\b', body, re.I)
        if named:
            active_well = named[-1]
        if not active_well:
            continue
        key = wkey(active_well)
        # Ignore quoted historical text: WhatsApp exports repeat quoted messages
        # inside replies, but only the newly authored lines define this transition.
        state_text = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
        restarted = bool(re.search(r'^\s*[*•-]?\s*(?:the\s+)?well\s+(?:has\s+)?restarted(?:\s+again)?[.!]?\s*$|^\s*[*•-]?\s*returned\s+to\s+running\s+status[.!]?\s*$|^\s*[*•-]?\s*the\s+well\s+is\s+back\s+to\s+run(?:ning)?\b.*$', state_text, re.I | re.M))
        stopped = bool(re.search(r'\b(?:the\s+)?well\s+(?:has\s+)?stopped\s+again\b|\bwell\s+has\s+stopped\b', state_text, re.I))
        if restarted and not stopped:
            opened[key] = (active_well, ts)
        elif stopped and key in opened:
            well, start = opened.pop(key)
            a, b = max(start, t0), min(ts, t1)
            if b > a:
                runs.append({'well': well, 'key': key, 'start': a, 'end': b,
                    'source': 'Weekly MD WhatsApp restart/stop messages',
                    'evidence': f'Explicit restart at {start:%d-%b-%Y %H:%M}; stopped again at {ts:%d-%b-%Y %H:%M}.',
                    'event_type': 'reported_running_interval'})
    return runs


def _subtract_running_intervals(events, runs):
    """Remove explicitly reported running periods from daily stopped windows."""
    by_key = {}
    for run in runs:
        by_key.setdefault(run['key'], []).append(run)
    output = []
    for event in events:
        pieces = [(event['start'], event['end'])]
        for run in by_key.get(event['key'], []):
            remaining = []
            for a, b in pieces:
                if run['end'] <= a or run['start'] >= b:
                    remaining.append((a, b))
                else:
                    if run['start'] > a:
                        remaining.append((a, run['start']))
                    if run['end'] < b:
                        remaining.append((run['end'], b))
            pieces = remaining
        for a, b in pieces:
            if b > a:
                output.append({**event, 'start': a, 'end': b,
                    'evidence': event['evidence'] + ' Explicit WhatsApp running interval excluded.'})
    return output

def load_md_events(path, t0, t1, log_fn=None):
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    status_events = _daily_text_events(content, t0, t1)
    status_events = _subtract_running_intervals(status_events, _whatsapp_running_intervals(content, t0, t1))
    images = list(_image_paths(path, content))
    explicit_events = []
    if log_fn:
        log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines = _ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn:
                log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found = _events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}', t1)
        explicit_events.extend(found)
        if log_fn:
            log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')

    # Explicit OCR rows supersede the daily status fallback only for the
    # particular 6AM-to-6AM report window they belong to. The previous
    # well-level exclusion discarded every other day's status for that well,
    # which could turn a full-week shutdown into only 89% downtime.
    def same_daily_window(status, explicit):
        a = pd.Timestamp(status['start'])
        b = pd.Timestamp(status['end'])
        # Daily report windows are 06:00 to 06:00; anchor to the status window.
        return (explicit['start'] < b and explicit['end'] > a)
    fallback_events = [
        e for e in status_events
        if not any(x['key'] == e['key'] and same_daily_window(e, x)
                   for x in explicit_events)
    ]
    if log_fn and explicit_events:
        log_fn(f'Explicit shutdown rows superseded daily status fallback only in overlapping daily window(s); retained non-overlapping daily status evidence.')

    clean = []
    for e in explicit_events + fallback_events:
        a = max(pd.Timestamp(e['start']), t0)
        b = min(pd.Timestamp(e['end']), t1)
        if b > a:
            clean.append({**e, 'start': a, 'end': b})
    clean.sort(key=lambda z: (z['key'], z['start']))
    merged = []
    for e in clean:
        if merged and merged[-1]['key'] == e['key'] and e['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent evidence'
        else:
            merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events = load_md_events(path, t0, t1, log_fn)
    content = Path(path).read_text(encoding='utf-8', errors='ignore')
    reported_runs = _whatsapp_running_intervals(content, t0, t1)

    # Daily Stopped Wells lists provide coarse daily status, not precise event
    # boundaries. Apply them as downtime only when they cover the complete
    # reporting window (e.g. a well listed as stopped in every daily summary).
    # For partial-week appearances, retain the independently calculated
    # ForeSite downtime and expose a reconciliation conflict instead of
    # converting one daily status snapshot into 24 hours of downtime.
    status_by_key = {}
    for event in events:
        if event.get('source') == 'Weekly MD - Daily Surveillance Summary text':
            status_by_key.setdefault(event['key'], []).append(event)

    expected_seconds = max((t1 - t0).total_seconds(), 1)
    held_status_keys = set()
    for key, items in status_by_key.items():
        intervals = sorted((pd.Timestamp(e['start']), pd.Timestamp(e['end'])) for e in items)
        covered = 0.0
        cursor = None
        for a, b in intervals:
            if cursor is None or a > cursor:
                covered += max(0.0, (b - a).total_seconds())
                cursor = b
            elif b > cursor:
                covered += (b - cursor).total_seconds()
                cursor = b
        if covered < expected_seconds - 60:
            held_status_keys.add(key)

    held_events = [e for e in events
                   if e['key'] in held_status_keys
                   and e.get('source') == 'Weekly MD - Daily Surveillance Summary text']
    events_to_apply = [e for e in events if e not in held_events]
    applied, conflicts = _apply_events(events_to_apply, results, t0, t1)
    for r in results:
        if r['key'] in held_status_keys:
            held = [e for e in held_events if e['key'] == r['key']]
            estimated = sum((e['end'] - e['start']).total_seconds() for e in held)
            conflicts.append({
                'well': r['well'],
                'daily_pct': estimated / expected_seconds * 100,
                'foresite_pct': r.get('calc_down_pct', r.get('down_pct')),
                'review': ('Daily status lists this well as stopped for only part of the reporting '
                           'window. The daily snapshot does not establish exact stop/restart '
                           'boundaries for the remaining period; ForeSite-calculated downtime '
                           'was retained instead of treating the entire daily window as a '
                           'verified shutdown event.')
            })
            r['notes'] = list(r.get('notes', [])) + [
                'Partial-week Daily Stopped Wells status is retained as supporting evidence only. '
                'ForeSite-calculated downtime was retained pending exact Shutdown Events timestamps.'
            ]

    # When a daily summary gives a complete, internally consistent fleet count
    # (tracked = running + stopped + miscommunication), the known well list can
    # resolve wells not individually named under Stopped/Miscommunication as
    # running. Apply this only when the tracked count matches the supplied
    # master well set and the well is running in EVERY daily report in-window.
    blocks = list(re.finditer(r'\(('+DATE+r'\s+'+TIME+r')\)\s*to\s*\(('+DATE+r'\s+'+TIME+r')\)', content, re.I))
    if blocks and len(results) > 0:
        running_windows = {r['key']: [] for r in results}
        valid_windows = 0
        for i, bm in enumerate(blocks):
            a, b = _dt(bm.group(1)), _dt(bm.group(2))
            if a is None or b is None or b <= a or b <= t0 or a >= t1:
                continue
            block = content[bm.end():blocks[i+1].start() if i+1 < len(blocks) else len(content)]
            def count(label):
                m = re.search(rf'^{label}\s*:\s*(\d+)', block, re.I | re.M)
                return int(m.group(1)) if m else None
            tracked, running, stopped, comm = (count('Total Wells Tracked'), count('Running'), count('Stopped'), count('Miscommunication'))
            if None in (tracked, running, stopped, comm) or tracked != running + stopped + comm:
                continue
            sm = re.search(r'Stopped\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:Miscommunication\s+Wells|$)', block, re.I | re.S)
            mm = re.search(r'Miscommunication\s+Wells\s*\([^)]*\)\s*:\s*(.*?)(?:$)', block, re.I | re.S)
            def names(m):
                if not m: return set()
                found = set()
                for line in m.group(1).splitlines():
                    for item in re.split(r',|;|\band\b', line, flags=re.I):
                        name = item.strip(' -*•\t')
                        if name and name.lower() not in {'none', 'no wells', 'n/a', 'na'}:
                            found.add(wkey(name))
                return found
            stopped_names, comm_names = names(sm), names(mm)
            if len(stopped_names) != stopped or len(comm_names) != comm:
                continue
            nonrunning = stopped_names | comm_names
            valid_windows += 1
            for r in results:
                if r['key'] not in nonrunning:
                    running_windows[r['key']].append((max(a,t0), min(b,t1)))
        explicit_by_key = {}
        for e in events:
            if e.get('event_type') == 'explicit_shutdown':
                explicit_by_key.setdefault(e['key'], []).append(e)
        for r in results:
            wins = running_windows.get(r['key'], [])
            coverage = sum(max(0, (b-a).total_seconds()) for a,b in wins)
            expected = (t1-t0).total_seconds()
            if valid_windows and coverage >= expected - 60 and not explicit_by_key.get(r['key']):
                r['down_min'] = 0.0; r['down_h'] = 0.0; r['down_pct'] = 0.0; r['calc_down_pct'] = 0.0
                r['events'] = []; r['down_mask'] = pd.Series(False, index=pd.date_range(t0,t1,freq='min',inclusive='left'))
                r['state_end'] = 'Running'; r['unknown_h'] = 0.0; r['uptime_h'] = expected/3600
                r['mode'] = 'Daily Summary fleet-status inference (running all reporting days)'
                r['notes'] = list(r.get('notes', [])) + ['Daily Summary fleet counts reconcile; well was not listed as stopped or in miscommunication in every daily window. ForeSite-only short stop flags were overridden.']
    return applied, conflicts

def _apply_events(events, results, t0, t1):
    by_key = {}
    for e in events:
        by_key.setdefault(e['key'], []).append(e)
    applied, conflicts = [], []
    total_h = (t1 - t0).total_seconds() / 3600
    total_min = int(round((t1 - t0).total_seconds() / 60))
    result_keys = {r['key'] for r in results}
    for key, items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well': items[0]['well'],
                              'daily_pct': sum((e['end']-e['start']).total_seconds() for e in items) / ((t1-t0).total_seconds()) * 100,
                              'foresite_pct': None,
                              'review': 'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items = by_key.get(r['key'], [])
        if not items:
            continue
        # Minute-resolution event mask lets us reconcile downtime with ForeSite's
        # evidence/unknown masks without double-counting overlapping minutes.
        idx = pd.date_range(t0, t1, freq='min', inclusive='left')
        event_mask = pd.Series(False, index=idx)
        for e in items:
            event_mask.loc[(event_mask.index >= e['start']) & (event_mask.index < e['end'])] = True
        daily_min = sum((e['end'] - e['start']).total_seconds() / 60 for e in items)
        base_evidence = r.get('evidence_mask')
        if isinstance(base_evidence, pd.Series) and len(base_evidence):
            base_evidence = base_evidence.reindex(idx, fill_value=False).astype(bool)
            known_mask = base_evidence | event_mask
            r['unknown_h'] = max(0.0, (total_min - int(known_mask.sum())) / 60)
            r['uptime_h'] = max(0.0, total_h - daily_min / 60 - r['unknown_h'])
        else:
            r['unknown_h'] = 0.0
            r['uptime_h'] = max(0.0, total_h - daily_min / 60)
        r['events'] = [{'start': e['start'], 'end': e['end'],
                        'dur_min': (e['end']-e['start']).total_seconds()/60,
                        'source': e['source'], 'evidence': e['evidence']} for e in items]
        r['down_min'] = daily_min
        r['down_h'] = daily_min / 60
        r['down_pct'] = daily_min / total_min * 100 if total_min else 0.0
        r['calc_down_pct'] = r['down_pct']
        r['down_mask'] = event_mask
        if event_mask.iloc[-1]:
            r['state_end'] = 'Stopped'
        r['mode'] = 'Daily Surveillance Summary explicit events / status fallback'
        r['notes'] = list(r.get('notes', [])) + [
            'Downtime derived from Daily Surveillance Summary evidence in the Weekly MD; explicit Shutdown Events rows take precedence over daily status-only fallback.'
        ]
        applied.extend({'Well': r['well'], 'From': e['start'], 'To': e['end'],
                        'Duration (h)': round((e['end']-e['start']).total_seconds()/3600, 3),
                        'Evidence': e['evidence']} for e in items)
    return applied, conflicts

# Legacy workbook reader retained for older locally generated workbooks only.
def load_daily_events(path,t0,t1):
    xls=pd.ExcelFile(path)
    sheet=next((s for s in ('Raw stopped windows','Shutdown Events','Shutdown events') if s in xls.sheet_names),None)
    if sheet is None: raise ValueError("Daily summary workbook must include 'Raw stopped windows' (Well, From, To).")
    df=pd.read_excel(path,sheet_name=sheet); cols={str(c).strip().lower():c for c in df.columns}
    def find(*names): return next((cols[n] for n in names if n in cols),None)
    wc,fc,tc=find('well','well name'),find('from','start','stop'),find('to','end','restart')
    if not all((wc,fc,tc)): raise ValueError(f"Sheet '{sheet}' requires Well, From and To columns.")
    rows=[]
    for _,row in df.iterrows():
        well=str(row[wc]).strip(); a=_dt(row[fc]); b=_dt(row[tc])
        if not well or well.lower()=='nan' or a is None or b is None or b<=a: continue
        a=max(a,t0); b=min(b,t1)
        if b>a: rows.append({'well':well,'key':wkey(well),'start':a,'end':b,'source':'Daily Summary workbook','evidence':'Explicit stopped window'})
    rows.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in rows:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
        else: merged.append(dict(e))
    return merged

def apply_daily_events(path,results,t0,t1):
    events=load_daily_events(path,t0,t1)
    explicit_review=set()
    try:
        xls=pd.ExcelFile(path)
        if 'Weekly overview check' in xls.sheet_names:
            chk=pd.read_excel(path,sheet_name='Weekly overview check')
            if 'Well' in chk.columns and 'Review' in chk.columns:
                for _,row in chk.iterrows():
                    review=str(row.get('Review','')).lower()
                    if any(word in review for word in ('conflict','verify','reconcile','review')):
                        explicit_review.add(wkey(row.get('Well')))
    except Exception: pass
    safe=[]; conflicts=[]
    for e in events:
        if e['key'] in explicit_review:
            conflicts.append({'well':e['well'],'daily_pct':None,'foresite_pct':None,'review':'Daily Summary workbook explicitly flags this well for reconciliation; manual review required.'})
        else: safe.append(e)
    a,c=_apply_events(safe,results,t0,t1)
    return a, conflicts+c
