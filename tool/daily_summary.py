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

def _parse_event_line(line, source):
    # Accept rows such as WELL | 21-Dec-2026 10:00 | 21-Dec-2026 14:30 | 4h
    s=re.sub(r'\s+',' ',line).strip(' |\t')
    # OCR often collapses table cell boundaries to spaces, so accept either
    # explicit delimiters or whitespace between the well and date columns.
    m=re.search(r'^([A-Z][A-Z0-9 _-]{1,30}?)\s*[|,;\t ]+('+DATE+r'\s+'+TIME+r')\s*[|,;\t ]+('+DATE+r'\s+'+TIME+r')',s,re.I)
    if not m: return None
    well=m.group(1).strip(' -|')
    a,b=_dt(m.group(2)),_dt(m.group(3))
    if not well or a is None or b is None or b<=a: return None
    return {'well':well,'key':wkey(well),'start':a,'end':b,'source':source,'evidence':s}

def _events_from_ocr(lines, source):
    out=[]; in_shutdown=False
    for line in lines:
        low=line.lower()
        if 'shutdown event' in low or ('well' in low and 'from' in low and 'to' in low): in_shutdown=True
        if in_shutdown:
            e=_parse_event_line(line,source)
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
            if well and re.match(r'^[A-Z][A-Z0-9 -]{1,30}$',well,re.I):
                out.append({'well':well,'key':wkey(well),'start':max(a,t0),'end':min(b,t1),
                            'source':'Weekly MD - Daily Surveillance Summary text',
                            'evidence':'Listed under Stopped Wells for the daily 6 AM-to-6 AM reporting window.'})
    return [e for e in out if e['end']>e['start']]

def load_md_events(path, t0, t1, log_fn=None):
    content=Path(path).read_text(encoding='utf-8',errors='ignore')
    events=_daily_text_events(content,t0,t1)
    images=list(_image_paths(path,content))
    if log_fn: log_fn(f'Weekly MD: found {len(images)} screenshot/image asset(s).')
    for img in images:
        lines=_ocr_lines(img)
        if any(x.startswith('__OCR_ERROR__') for x in lines):
            if log_fn: log_fn(f'OCR unavailable for {os.path.basename(img)}: {lines[0]}')
            continue
        found=_events_from_ocr(lines, f'Weekly MD screenshot: {os.path.basename(img)}')
        events.extend(found)
        if log_fn: log_fn(f'OCR {os.path.basename(img)}: {len(found)} explicit shutdown event row(s) detected.')
    # Clip, sort, and merge overlapping/adjacent evidence for each well.
    clean=[]
    for e in events:
        a=max(pd.Timestamp(e['start']),t0); b=min(pd.Timestamp(e['end']),t1)
        if b>a: clean.append({**e,'start':a,'end':b})
    clean.sort(key=lambda z:(z['key'],z['start']))
    merged=[]
    for e in clean:
        if merged and merged[-1]['key']==e['key'] and e['start']<=merged[-1]['end']:
            merged[-1]['end']=max(merged[-1]['end'],e['end'])
            merged[-1]['evidence'] += ' | merged overlapping/adjacent daily evidence'
        else: merged.append(dict(e))
    return merged

def apply_md_events(path, results, t0, t1, log_fn=None):
    events=load_md_events(path,t0,t1,log_fn)
    return _apply_events(events,results,t0,t1)

def _apply_events(events, results, t0, t1):
    by_key={}
    for e in events: by_key.setdefault(e['key'],[]).append(e)
    applied,conflicts=[],[]
    total_h=(t1-t0).total_seconds()/3600
    result_keys={r['key'] for r in results}
    for key,items in by_key.items():
        if key not in result_keys:
            conflicts.append({'well':items[0]['well'],'daily_pct':sum((e['end']-e['start']).total_seconds() for e in items)/((t1-t0).total_seconds())*100,
                              'foresite_pct':None,'review':'Well appears in Daily Summary evidence but is absent from current ForeSite master list; verify lift group / exports.'})
    for r in results:
        items=by_key.get(r['key'],[])
        if not items: continue
        daily_min=sum((e['end']-e['start']).total_seconds()/60 for e in items)
        daily_pct=daily_min/((t1-t0).total_seconds()/60)*100
        r['events']=[{'start':e['start'],'end':e['end'],'dur_min':(e['end']-e['start']).total_seconds()/60,
                      'source':e['source'],'evidence':e['evidence']} for e in items]
        r['down_min']=daily_min; r['down_h']=daily_min/60; r['down_pct']=daily_pct
        r['unknown_h']=max(0.0,float(r.get('unknown_h',0))-r['down_h'])
        r['uptime_h']=max(0.0,total_h-r['down_h']-r['unknown_h'])
        r['state_end']='Stopped' if items[-1]['end']>=t1 else r.get('state_end','Unknown')
        r['mode']='Daily Surveillance Summary (Weekly MD evidence)'
        r['notes']=list(r.get('notes',[]))+['Downtime derived from Daily Surveillance Summary evidence embedded/linked in the Weekly MD; overlapping intervals merged.']
        applied.extend({'Well':r['well'],'From':e['start'],'To':e['end'],
                        'Duration (h)':round((e['end']-e['start']).total_seconds()/3600,3),'Evidence':e['evidence']} for e in items)
    return applied,conflicts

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
