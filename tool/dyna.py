"""Dynamometer card screenshots for RRL wells (optional upload, last uploaded one is reused)."""
import os
import re
import shutil
import pandas as pd
from .config import wkey
from .analysis import well_pattern

EXT = (".png", ".jpg", ".jpeg")
MAX_PER_WELL = 2


def _folder(data_dir, key):
    return os.path.join(data_dir, "dynacards", key)


def store_uploads(paths, rrl_wells, data_dir, today):
    """Match screenshots to RRL wells by well name in the file name; copy them into data/dynacards/<WELL>/.
    Returns (saved: {key: [dest paths]}, unmatched: [file names])."""
    pats = {wkey(w): well_pattern(w) for w in rrl_wells}
    saved, unmatched = {}, []
    for p in paths:
        base = os.path.basename(p)
        stem = os.path.splitext(base)[0]
        hit = [k for k, pat in pats.items() if pat and pat.search(stem)]
        if len(hit) != 1:
            unmatched.append(base + ("" if not hit else " (matches several wells)"))
            continue
        k = hit[0]
        dest_dir = _folder(data_dir, k)
        os.makedirs(dest_dir, exist_ok=True)
        root, ext = os.path.splitext(os.path.join(dest_dir, f"{today:%Y-%m-%d}_{re.sub(r'[^A-Za-z0-9._-]+', '_', base)}"))
        dest, n = root + ext, 2
        while os.path.exists(dest):
            dest = f"{root}_{n}{ext}"
            n += 1
        shutil.copyfile(p, dest)
        saved.setdefault(k, []).append(dest)
    return saved, unmatched


def latest(data_dir, key):
    """Most recently uploaded dynacard(s) for a well: (paths, date) or ([], None)."""
    d = _folder(data_dir, key)
    if not os.path.isdir(d):
        return [], None
    files = sorted(f for f in os.listdir(d) if f.lower().endswith(EXT))
    dated = [(f[:10], f) for f in files if re.match(r"\d{4}-\d{2}-\d{2}_", f)]
    if not dated:
        return [], None
    newest = dated[-1][0]
    sel = [os.path.join(d, f) for dt, f in dated if dt == newest][-MAX_PER_WELL:]
    return sel, pd.to_datetime(newest)


def pick(data_dir, key, uploaded_now, today, old_days=14):
    """Return dict(paths, caption, status) or None when the well has no dynacard at all."""
    if uploaded_now:
        return {"paths": uploaded_now[-MAX_PER_WELL:], "status": "uploaded this run",
                "caption": f"Dynamometer card uploaded {today:%d-%b-%Y}.", "date": today}
    paths, dt = latest(data_dir, key)
    if not paths:
        return None
    age = (today - dt).days
    cap = f"Last uploaded dynamometer card ({dt:%d-%b-%Y}) - not updated for this report."
    if age > old_days:
        cap += f" It is {age} days old."
    return {"paths": paths, "status": f"last uploaded ({age} days old)", "caption": cap, "date": dt}
