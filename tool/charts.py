"""Charts (matplotlib): per-well trend panels, downtime / uptime bars, running-stopped chart."""
import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

NAVY, TEAL, ORANGE, RED, GREY = "#1F5F7F", "#2E9CCA", "#E8833A", "#C0392B", "#7F8C8D"

# panels per lift: list of (left channels, right channels); each channel = (key, label, colour, scale)
PANELS = {
    "ESP": [
        ([("pip", "PIP (psi)", NAVY, 1)], [("thp", "THP (psi)", ORANGE, 1)]),
        ([("amps", "Motor amps (A)", NAVY, 1)], [("freq", "Frequency (Hz)", ORANGE, 1)]),
        ([("mtemp", "Motor temp (F)", NAVY, 1)], [("vib", "Vibration (g)", ORANGE, 1), ("vibz", "Vibration Z (g)", TEAL, 1)]),
    ],
    "RRL": [
        ([("fill", "Pump fillage (%)", NAVY, 1)], [("spm", "SPM", ORANGE, 1)]),
        ([("maxload", "Max load (klb)", NAVY, 0.001), ("minload", "Min load (klb)", TEAL, 0.001)], []),
        ([("fpress", "Flowline pressure (psi)", NAVY, 1)], [("ftemp", "Flowline temp (F)", ORANGE, 1)]),
    ],
    "NF": [
        ([("dhp", "Downhole gauge pressure (psi)", NAVY, 1)], [("thp", "THP (psi)", ORANGE, 1), ("fpress", "Flowline pressure (psi)", TEAL, 1)]),
        ([("dht", "Downhole gauge temp (F)", NAVY, 1)], [("ftemp", "Flowline temp (F)", ORANGE, 1)]),
    ],
}
ZERO_OK = {"amps", "freq", "spm", "maxload", "minload", "fill"}  # a zero is meaningful for these


def _series(df, ch, scale, t0, t1):
    if ch not in df:
        return None
    s = df[ch].dropna()
    s = s[(s.index >= t0) & (s.index < t1)]
    if s.empty:
        return None
    if ch not in ZERO_OK and (s > 0).any():
        s = s[s > 0]  # zeros on pressure/temperature/vibration are sensor drop-outs
    return s * scale


def well_chart(r, t0, t1, path):
    df, lift = r["df"], r["lift"]
    panels = []
    if df is not None and not df.empty:
        for left, right in PANELS[lift]:
            ls = [(lab, col, _series(df, ch, sc, t0, t1)) for ch, lab, col, sc in left]
            rs = [(lab, col, _series(df, ch, sc, t0, t1)) for ch, lab, col, sc in right]
            ls, rs = [x for x in ls if x[2] is not None], [x for x in rs if x[2] is not None]
            if ls or rs:
                panels.append((ls, rs))
    n = max(len(panels), 1)
    fig, axes = plt.subplots(n, 1, figsize=(11, 1.75 * n + 0.8), sharex=True, squeeze=False)
    axes = axes[:, 0]
    if not panels:
        axes[0].text(0.5, 0.5, "No Foresite data available", ha="center", va="center", fontsize=14, color=GREY)
        axes[0].set_axis_off()
    for ax, (ls, rs) in zip(axes, panels):
        for lab, col, s in ls:
            ax.plot(s.index, s.values, color=col, lw=0.9, drawstyle="steps-post", label=lab)
        ax.grid(alpha=0.25)
        ax.tick_params(labelsize=8)
        if ls:
            ax.set_ylabel(" / ".join(l for l, _, _ in ls), fontsize=8, color=ls[0][1])
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = [], []
        if rs:
            ax2 = ax.twinx()
            for lab, col, s in rs:
                ax2.plot(s.index, s.values, color=col, lw=0.9, drawstyle="steps-post", label=lab)
            ax2.set_ylabel(" / ".join(l for l, _, _ in rs), fontsize=8, color=rs[0][1])
            ax2.tick_params(labelsize=8)
            h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=4, frameon=False)
        for ev in r["events"]:
            ax.axvspan(ev["start"], ev["end"], color=RED, alpha=0.18, lw=0)
    axes[-1].set_xlim(t0, t1)
    axes[-1].xaxis.set_major_locator(mdates.DayLocator())
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d-%b"))
    fig.suptitle(f"{r['well']} | {lift} - weekly trends" + ("   (shaded = stopped)" if r["events"] else ""),
                 fontsize=10, fontweight="bold", x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(path, dpi=110)
    plt.close(fig)


def bar_chart(names, values, title, path, ylabel, color=NAVY, ref=None, fmt="{:.0f}"):
    fig, ax = plt.subplots(figsize=(11, 3.3))
    x = np.arange(len(names))
    ax.bar(x, values, color=color, width=0.7)
    for xi, v in zip(x, values):
        ax.text(xi, v, fmt.format(v), ha="center", va="bottom", fontsize=7)
    if ref is not None:
        ax.axhline(ref, color=GREY, lw=0.8, ls="--")
    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=90, fontsize=7)
    ax.set_ylabel(ylabel, fontsize=8)
    ax.set_title(title, fontsize=10, fontweight="bold")
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)
    if len(values):
        ax.set_ylim(0, max(max(values) * 1.15, 1))
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def uptime_downtime_pie(lift, uptime_h, downtime_h, path):
    """One lift-type pie: share of total hours spent running vs stopped."""
    fig, ax = plt.subplots(figsize=(4.0, 2.8))
    vals = [max(float(uptime_h), 0.0), max(float(downtime_h), 0.0)]
    if sum(vals) <= 0:
        vals = [1.0, 0.0]
    ax.pie(vals, labels=["Uptime", "Downtime"], autopct=lambda p: f"{p:.1f}%" if p > 0 else "",
           startangle=90, counterclock=False, textprops={"fontsize": 8},
           colors=[NAVY, RED], wedgeprops={"linewidth": 1, "edgecolor": "white"})
    ax.set_title(f"{lift} | Uptime vs Downtime", fontsize=10, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def running_stopped_chart(counts, path):
    """counts: {lift: (running, stopped)}"""
    fig, ax = plt.subplots(figsize=(5.2, 2.4))
    lifts = list(counts)
    run = [counts[l][0] for l in lifts]
    stp = [counts[l][1] for l in lifts]
    y = np.arange(len(lifts))
    ax.barh(y, run, color=NAVY, label="Running")
    ax.barh(y, stp, left=run, color=RED, label="Stopped")
    for yi, a, b in zip(y, run, stp):
        ax.text(a / 2, yi, str(a), ha="center", va="center", color="white", fontsize=9)
        if b:
            ax.text(a + b / 2, yi, str(b), ha="center", va="center", color="white", fontsize=9)
    ax.set_yticks(y)
    ax.set_yticklabels(lifts)
    ax.invert_yaxis()
    ax.set_title("Running & Stopped Wells (end of week)", fontsize=9, fontweight="bold")
    ax.legend(fontsize=7, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1.0))
    ax.tick_params(labelsize=8)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def pump_chart(rec, a, curve, path):
    """Pump page figure: inflow/outflow, optional head-capacity curve, operating range, loading."""
    from .pump import head_curve
    GREEN, YEL = "#CDE8D0", "#FBE7A1"
    panels = ["io"] if rec.get("io") is not None else []
    if curve is not None:
        panels.append("head")
    panels += ["range", "load"]
    fig, axes = plt.subplots(1, len(panels), figsize=(11, 3.3), squeeze=False)
    axes = axes[0]
    for ax, kind in zip(axes, panels):
        ax.tick_params(labelsize=7)
        ax.grid(alpha=0.25)
        if kind == "io":
            io = rec["io"]
            ax.plot(io["rate"], io["inflow"], color=NAVY, lw=1.4, marker="o", ms=3, label="Inflow (reservoir)")
            ax.plot(io["rate"], io["outflow"], color=ORANGE, lw=1.4, marker="o", ms=3, label="Outflow (system + ESP)")
            if rec.get("rate") and rec.get("pip"):
                ax.plot([rec["rate"]], [rec["pip"]], marker="D", color=RED, ms=7, ls="", label="ESP analysis point")
            if a["q"] is not None and not pd.isna(a["q"]):
                ax.axvline(a["q"], color=GREY, ls="--", lw=1, label="Last well test rate")
            ax.set_xlabel("Liquid rate (STB/d)", fontsize=8)
            ax.set_ylabel("Pressure at pump intake (psia)", fontsize=8)
            ax.set_title("Inflow / Outflow", fontsize=9, fontweight="bold")
            ax.legend(fontsize=6.5, frameon=False, loc="upper right")
        elif kind == "head":
            top = max(rec["qmax"] * 1.35, (a["q"] or 0) * 1.1)
            qs = np.linspace(1, top, 200)
            ax.axvspan(a["qmin"], a["qmax"], color=GREEN, alpha=0.6, lw=0, label="Operating range")
            h1 = head_curve(curve, rec["stages"], rec.get("head_tuning"), rec["freq"], qs)
            ax.plot(qs, h1, color=NAVY, lw=1.5, label=f"{rec['freq']:.0f} Hz (analysis)")
            if abs(a["f"] - rec["freq"]) >= 0.5:
                ax.plot(qs, head_curve(curve, rec["stages"], rec.get("head_tuning"), a["f"], qs), color=TEAL, lw=1.2,
                        ls="--", label=f"{a['f']:.0f} Hz (this week)")
            if rec.get("rate") and rec.get("tdh"):
                ax.plot([rec["rate"]], [rec["tdh"]], marker="D", color=RED, ms=7, ls="", label="ESP analysis point")
            if a["q"] is not None and not pd.isna(a["q"]):
                ax.axvline(a["q"], color=GREY, ls="--", lw=1)
            ax.set_xlabel("Liquid rate (bpd)", fontsize=8)
            ax.set_ylabel("Total head (ft)", fontsize=8)
            ax.set_title("Pump head curve", fontsize=9, fontweight="bold")
            ax.legend(fontsize=6.5, frameon=False, loc="upper right")
        elif kind == "range":
            qmin, qmax = a["qmin"], a["qmax"]
            w = qmax - qmin
            near = w * 0.10
            xmax = max(qmax * 1.25, (a["q"] or 0) * 1.1)
            for x0, x1, c in ((0, qmin, "#F4B6B0"), (qmin, qmin + near, YEL), (qmin + near, qmax - near, GREEN),
                              (qmax - near, qmax, YEL), (qmax, xmax, "#F4B6B0")):
                ax.barh([0], [x1 - x0], left=x0, color=c, height=0.5, edgecolor="white")
            if rec.get("rate"):
                ax.plot([rec["rate"]], [0.38], marker="v", color=NAVY, ms=8, ls="", label="ESP analysis")
            if a["q"] is not None and not pd.isna(a["q"]):
                ax.plot([a["q"]], [-0.38], marker="^", color=RED, ms=8, ls="", label="Last well test")
            ax.set_ylim(-0.7, 0.7)
            ax.set_yticks([])
            ax.set_xlim(0, xmax)
            ax.set_xlabel("Liquid rate (bpd)", fontsize=8)
            ax.set_title(f"Operating range at {a['f']:.0f} Hz", fontsize=9, fontweight="bold")
            ax.text(qmin, 0.55, f"{qmin:.0f}", ha="center", fontsize=7)
            ax.text(qmax, 0.55, f"{qmax:.0f}", ha="center", fontsize=7)
            ax.legend(fontsize=6.5, frameon=False, loc="lower right")
            ax.grid(False)
        else:
            names, vals, cols = [], [], []
            if rec.get("motor_load"):
                names.append("Motor load\n(analysis)"); vals.append(rec["motor_load"]); cols.append(NAVY)
            if rec.get("shaft_load"):
                names.append("Shaft load\n(analysis)"); vals.append(rec["shaft_load"]); cols.append(TEAL)
            if a.get("motor_load"):
                names.append("Motor load\n(this week)"); vals.append(a["motor_load"]); cols.append(ORANGE)
            ax.bar(range(len(vals)), vals, color=cols, width=0.6)
            for i, v in enumerate(vals):
                ax.text(i, v + 1, f"{v:.0f}%", ha="center", fontsize=7)
            ax.axhline(100, color=RED, lw=1, ls="--")
            ax.set_xticks(range(len(vals)))
            ax.set_xticklabels(names, fontsize=7)
            ax.set_ylim(0, 120)
            ax.set_ylabel("% of rating", fontsize=8)
            ax.set_title("Loading", fontsize=9, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def production_history_chart(history, well, path):
    """Plot chronological well-test history as a production and water-cut trend."""
    valid = [x for x in history if x.get("date") is not None]
    fig, axes = plt.subplots(2, 1, figsize=(9.8, 3.6), sharex=True)
    if not valid:
        axes[0].text(0.5, 0.5, "No historical well-test data available", ha="center", va="center")
        axes[0].set_axis_off(); axes[1].set_axis_off()
    else:
        dates = [x["date"] for x in valid]
        for key, label, marker in (("oil", "Oil rate (BOPD)", "o"), ("liq", "Liquid rate (BFPD)", "s")):
            vals = [float(x[key]) if x.get(key) is not None and pd.notna(x.get(key)) else np.nan for x in valid]
            axes[0].plot(dates, vals, marker=marker, lw=1.6, ms=4, label=label)
        axes[0].set_ylabel("Rate (bpd)", fontsize=8)
        axes[0].legend(fontsize=7, frameon=False, ncol=2, loc="upper left")
        axes[0].grid(alpha=0.25)
        wc = [float(x["bsw"]) if x.get("bsw") is not None and pd.notna(x.get("bsw")) else np.nan for x in valid]
        axes[1].plot(dates, wc, marker="o", lw=1.5, ms=4, label="Water cut (%)")
        axes[1].set_ylabel("Water cut (%)", fontsize=8)
        axes[1].grid(alpha=0.25)
        axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%d-%b-%y"))
        axes[1].tick_params(axis="x", labelrotation=25, labelsize=7)
        axes[1].set_xlabel("Well-test date", fontsize=8)
    fig.suptitle(f"{well} | Production history trend", fontsize=10, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(path, dpi=130)
    plt.close(fig)
