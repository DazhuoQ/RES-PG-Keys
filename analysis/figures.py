"""Figures 4-8 of Section 5, as PDFs at the paper's sizes (acmart sigconf:
text width 7.0 in, column width 3.33 in), from the collected runs.

  figQualC.pdf  Q1, Figure 4: error rate of RES and RES-Repair
  figQualD.pdf  Q1, Figure 5: error rate of HiGHS on the simple cone
  figEffA.pdf   Q2, Figure 6: time vs witness share
  figEffB.pdf   Q2, Figure 7: time vs key amplification
  figScale.pdf  Q3, Figure 8: time vs graph size
  figures_summary.json   the plotted values

RESULTS holds q1_runs.json.gz, q2_runs.json.gz, q2_selection.json,
q2_structure.json, q3_runs.json.gz, and q3_scale.json.
Usage: python -m analysis.figures RESULTS OUT"""
import glob
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.font_manager as fm  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

from experiments.collect import load  # noqa: E402
from experiments.q2_efficiency import level_datasets  # noqa: E402

for f in glob.glob(os.path.expanduser("~/Library/Caches/TectonicProject.Tectonic/bundles/data/*/LinLibertine_R*.otf")):
    fm.fontManager.addfont(f)          # the paper's body font, if available

res, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
T = {}
for q in ("q1", "q2", "q3"):
    T.update({(r["ds"], r["t"], r["m"]): r for r in load(f"{res}/{q}_runs.json.gz")})
sel = json.load(open(f"{res}/q2_selection.json"))
ka = json.load(open(f"{res}/q2_structure.json"))
scale = json.load(open(f"{res}/q3_scale.json"))
med = lambda v: sorted(v)[len(v) // 2]
plt.rcParams.update({"font.size": 6.5, "font.family": "serif", "font.serif": ["Linux Libertine O", "DejaVu Serif"],
                     "mathtext.fontset": "custom", "mathtext.rm": "Linux Libertine O",
                     "mathtext.it": "Linux Libertine O:italic",
                     "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#9a9a94", "axes.linewidth": 0.6, "axes.grid": True, "grid.color": "#e6e5e0",
                     "grid.linewidth": 0.4, "xtick.major.width": 0.5, "ytick.major.width": 0.5, "xtick.major.size": 2,
                     "ytick.major.size": 2, "xtick.minor.size": 1, "ytick.minor.size": 1, "axes.titlesize": 6.5,
                     "axes.titlepad": 3, "legend.fontsize": 6.5,
                     "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "axes.labelsize": 8})

LW, MS = 1.1, 4
M = [("CP-SAT", "CP-SAT", "#eda100", "D", ":"), ("SCIP", "SCIP", "#1baf7a", "s", "-."),
     ("HiGHS", "HiGHS", "#eb6834", "^", "--"), ("GF", "GF", "#2a78d6", "o", "-")]
LIMIT = {"AB": 1800, "E": 7200}


def tm(ds, t, m, lim):
    r = T.get((ds, t, m))
    if r is None:
        return None
    return max(r["time"], 1e-4) if r["status"] in ("optimal", "infeasible") else lim


def logstyle(ax, xs):
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    if max(xs) / min(xs) < 30:      # less than 1.5 decades: label 1-2-5 (or 1-3 for small shares)
        ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(subs=(1, 2, 5) if max(xs) >= 0.01 else (1, 3)))

        def lab(v, _):
            if 0.01 <= v < 1000:
                return f"{v:g}"
            e = int(f"{v:e}".split("e")[1]); m = round(v / 10 ** e)
            return f"$10^{{{e}}}$" if m == 1 else f"${m}\\cdot10^{{{e}}}$"
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lab))
    else:                           # one label per decade, whatever the font size
        ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(numticks=12))
    ax.yaxis.set_major_locator(matplotlib.ticker.LogLocator(numticks=8))
    ax.tick_params(pad=1.5)


def arrows(ax, xs, ys):
    """Arrows from the fastest baseline down to GF where the speed-up is largest and smallest."""
    base = [min(ys[m][i] for m, *_ in M if m != "GF") for i in range(len(xs))]
    sp = [b / g for b, g in zip(base, ys["GF"])]
    hi, lo = max(range(len(xs)), key=sp.__getitem__), min(range(len(xs)), key=sp.__getitem__)
    for i in sorted({hi, lo}):
        right = i < len(xs) / 2
        # exactly at the point's x; the heads stop at the edges of the two markers
        ax.annotate("", xy=(xs[i], ys["GF"][i]), xytext=(xs[i], base[i]), zorder=5,
                    arrowprops=dict(arrowstyle="<->,head_length=0.25,head_width=0.12", color="#222222", lw=0.6,
                                    shrinkA=MS / 2 + 0.6, shrinkB=MS / 2 + 0.6))
        ax.annotate(f"{sp[i]:,.0f}×" if sp[i] >= 10 else f"{sp[i]:.1f}×",
                    xy=(xs[i], (base[i] * ys["GF"][i]) ** 0.5), xytext=(6 if right else -6, 0),
                    textcoords="offset points", ha="left" if right else "right", va="center", color="#222222")
    return [sp[hi], sp[lo]]


def five(height=1.36):
    """One row of five panels across the text width."""
    fig, axs = plt.subplots(1, 5, figsize=(7.0, height), sharey=True)
    return fig, axs


def place(fig, axs, xlabel, ncol, gap_pt=1.5, **leg):
    """Put the x-axis label right under the tick labels and the legend right
    above the panel titles, gap_pt points away from them."""
    fig.canvas.draw(); r = fig.canvas.get_renderer()
    H = fig.bbox.height; g = gap_pt / 72 * fig.dpi / H
    bbs = [ax.get_tightbbox(r) for ax in axs]
    y0 = min(b.y0 for b in bbs) / H; y1 = max(b.y1 for b in bbs) / H
    x0 = min(ax.get_position().x0 for ax in axs); x1 = max(ax.get_position().x1 for ax in axs)
    fig.text((x0 + x1) / 2, y0 - g, xlabel, ha="center", va="top", fontsize=8)
    h, l = axs[-1].get_legend_handles_labels()
    fig.legend(h, [x.replace("\n", " ") for x in l], frameon=False, loc="lower center",
               bbox_to_anchor=(0.5, y1 + g), ncol=ncol, borderaxespad=0, borderpad=0, **leg)


def finish(fig, axs, xlabel, ylabel, name, top=0.86):
    axs[0].set_ylabel(ylabel)
    fig.tight_layout(pad=0.3, w_pad=0.6)
    place(fig, axs, xlabel, ncol=len(axs[-1].get_legend_handles_labels()[1]),
          handlelength=2.6, columnspacing=1.4)
    fig.savefig(f"{out}/{name}", bbox_inches="tight", pad_inches=0.01)


def lines(ax, xs, ys, ms=M):
    for m, lab, col, mk, ls in ms:
        ax.plot(xs, ys[m], color=col, lw=LW, ls=ls, marker=mk, ms=MS, label=lab, markeredgecolor="white",
                markeredgewidth=0.5)


summary = {}
# ---------- A: time vs witness share
NA = [("wwc_squad", "WWC"), ("so_acc@alt1", "SO"), ("fincen_ben", "FinCEN"), ("ilpg_sw2", "ILPG"), ("icij_dir", "ICIJ")]
fig, axs = five()
summary["A"] = {}
for ax, (ds, name) in zip(axs, NA):
    ts = [t for t in sel["A"][ds] if all(tm(ds, t, m, LIMIT["AB"]) is not None for m, *_ in M)]
    share = lambda t: max(ka[f"{ds}|{t}"]["target"], 1) / ka[f"{ds}|{t}"]["graph"]
    ts.sort(key=share)
    G = [ts[i * len(ts) // 5:(i + 1) * len(ts) // 5] for i in range(5)]
    xs = [med([share(t) for t in g]) for g in G]
    ys = {m: [med([tm(ds, t, m, LIMIT["AB"]) for t in g]) for g in G] for m, *_ in M}
    lines(ax, xs, ys)
    summary["A"][ds] = dict(n=len(ts), x=xs, speedup_max_min=arrows(ax, xs, ys), **ys)
    logstyle(ax, xs); ax.set_title(f"{name}")
finish(fig, axs, r"witness share $s(Q)$",
       "time (s)", "figEffA.pdf")

# ---------- B: time vs key amp
NB = [("WWC", "alternatives kept"), ("SO", "alternatives kept"), ("FinCEN", "alternatives kept"),
      ("ILPG", "laws under the rule"), ("ICIJ", "officers deletable")]
fig, axs = five()
summary["B"] = {}
for ax, (fam, name) in zip(axs, NB):
    ts0 = sel["B"][fam]
    lv = [(lambda t, i=i: level_datasets(fam, t)[i]) for i in range(len(level_datasets(fam, ts0[0])))]
    ts = [t for t in ts0 if all(tm(*f(t), m, LIMIT["AB"]) is not None for f in lv for m, *_ in M)
          and all(T[(*f(t), "GF")]["status"] == "optimal" for f in lv)]
    amp = lambda d, t: ka[f"{d}|{t}"]["cone"] / max(ka[f"{d}|{t}"]["target"], 1)
    xs = [med([amp(*f(t)) for t in ts]) for f in lv]
    ys = {m: [med([tm(*f(t), m, LIMIT["AB"]) for t in ts]) for f in lv] for m, *_ in M}
    lines(ax, xs, ys)
    summary["B"][fam] = dict(n=len(ts), x=xs, speedup_max_min=arrows(ax, xs, ys), **ys,
                             graph=[med([ka[f"{f(t)[0]}|{f(t)[1]}"]["graph"] for t in ts]) for f in lv])
    logstyle(ax, xs); ax.set_title(f"{fam}")
finish(fig, axs, r"key amplification $a(Q)$ (median over the fixed targets)",
       "time (s)", "figEffB.pdf")

# ---------- C, D: share of wrong results vs key coverage
LEVELS = [0, 20, 40, 60, 80, 100]
NE = [("wwc_squad@vdel", "WWC"), ("so_acc@alt1@vdel", "SO"), ("fincen_ben@vdel", "FinCEN"), ("ilpg_sw6@vdel", "ILPG"),
      ("icij_dir@capinf", "ICIJ")]


def wrong(ds, t, m, opt):
    r = T[(ds, t, m)]
    if m == "RES":
        return not r["valid"]
    return r["status"] != "optimal" or not r["valid"] or r["cost"] > opt


EFF = {"C": ([("RES", "RES", "#8e5bd6", "v", "--"),
              ("RES-Repair", "RES-Repair", "#d6487e", "s", "-.")], "figQualC.pdf"),
       "D": ([("HiGHS-simple-cone", "HiGHS restricted to the simple cone", "#eb6834", "^", "--")],
             "figQualD.pdf")}
GF_LINE = ("GF0", "GF", "#2a78d6", "o", "-")
for fid, (ls_, fname) in EFF.items():
    fig, axs = five(1.29)
    summary[fid] = {}
    for ax, (ds, name) in zip(axs, NE):
        dss = [f"{ds}@cov{p}" for p in LEVELS]
        n = 1 + max([t for (d, t, m) in T if d == dss[-1]], default=-1)
        ts = [t for t in range(n) if all((d, t, m) in T for d in dss for m in ["GF"] + [l[0] for l in ls_])
              and all(T[(d, t, "GF")]["status"] == "optimal" for d in dss)]
        ys = {m: [100 * sum(wrong(d, t, m, T[(d, t, "GF")]["cost"]) for t in ts) / len(ts) for d in dss]
              for m, *_ in ls_}
        ys["GF0"] = [0] * len(LEVELS)
        lines(ax, LEVELS, ys, ls_ + [GF_LINE])
        summary[fid][ds] = dict(n=len(ts), wrong_pct={m: v for m, v in ys.items() if m != "GF0"})
        ax.set_title(f"{name}"); ax.set_xticks(LEVELS); ax.set_ylim(-5, 105); ax.set_xlim(-8, 108)
        ax.set_yticks([0, 25, 50, 75, 100]); ax.tick_params(pad=1.5)
    finish(fig, axs, r"key coverage $\theta$ (%)", "error rate (%)", fname)

# ---------- E: time vs graph size, nested subsets
FS = [32, 16, 8, 4, 2, 1]
NS = [("ilpg_sw2", "ILPG"), ("icij_dir", "ICIJ")]
fig, axs = plt.subplots(1, 2, figsize=(3.33, 1.35), sharey=True)
summary["E"] = {}
for ax, (ds, name) in zip(axs, NS):
    lv = [(lambda t, F=F: f"{ds}@sz{F}t{t}") for F in FS]
    ts = [t for t in scale[ds] if all(tm(f(t), 0, m, LIMIT["E"]) is not None for f in lv for m, *_ in M)
          and all(T[(f(t), 0, "GF")]["status"] == "optimal" for f in lv)]
    xs = [med([scale[f"{f(t)}|0"]["graph"] for t in ts]) for f in lv]
    ys = {m: [med([tm(f(t), 0, m, LIMIT["E"]) for t in ts]) for f in lv] for m, *_ in M}
    lines(ax, xs, ys)
    summary["E"][ds] = dict(n=len(ts), x=xs, speedup_max_min=arrows(ax, xs, ys), **ys)
    logstyle(ax, xs); ax.set_title(f"{name}")
axs[0].set_ylabel("time (s)")
fig.tight_layout(pad=0.3, w_pad=0.6)
place(fig, axs, r"graph size $|E_{\mathrm{ed}}|$", ncol=4, handlelength=1.9, columnspacing=0.8, handletextpad=0.4)
fig.savefig(f"{out}/figScale.pdf", bbox_inches="tight", pad_inches=0.01)
json.dump(summary, open(f"{out}/figures_summary.json", "w"), indent=1)
print("ok")
