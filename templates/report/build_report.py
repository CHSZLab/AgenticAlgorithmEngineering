#!/usr/bin/env python3
"""Build the AAE experiment report: one page per tested hypothesis plus trajectory and accepted changes.

Usage: python3 build_report.py [REPORT_DIR]   (default: the directory of this script)

Reads REPORT_DIR/session.json and REPORT_DIR/experiments/NNN/{meta.json,change.patch},
writes the self-contained REPORT_DIR/report.html (no LaTeX needed) and REPORT_DIR/generated/*.tex,
and compiles REPORT_DIR/report.pdf with latexmk if it is installed.
Standard library only; safe to rerun after every experiment.
"""
import html
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

PAGE_LINES = 62      # rough number of \small text lines on one page
DIFF_MIN_LINES = 12  # always show at least this many diff lines
DIFF_LINES_PER_TEXT_LINE = 1.25  # \scriptsize listing lines per \small text line
DIFF_WIDTH = 112     # characters per \scriptsize listing line before it wraps
TABLE_MAX_ROWS = 14  # per-input rows shown on a page

# ---------------------------------------------------------------- text helpers
_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
            "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def esc(s):
    return "".join(_SPECIAL.get(c, c) for c in str(s))


def tex(s):
    """Plain text to LaTeX: `code` becomes \\texttt, $math$ is passed through, everything else is escaped."""
    if not s:
        return ""
    out = []
    for part in re.split(r"(`[^`]*`|\$[^$]+\$)", str(s)):
        if part.startswith("`") and part.endswith("`") and len(part) > 1:
            out.append(r"\texttt{" + esc(part[1:-1]) + "}")
        elif part.startswith("$") and part.endswith("$") and len(part) > 1:
            out.append(part)
        else:
            out.append(esc(part).replace("->", r"$\rightarrow$"))
    return "".join(out)


def num(x, digits=4):
    if x is None:
        return "--"
    if isinstance(x, str):  # text results (e.g. A/B ratios) are shown as given
        return tex(x)
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return "--"
    ax = abs(x)
    if ax != 0 and (ax >= 1e6 or ax < 1e-3):
        m, e = f"{x:.3e}".split("e")
        return f"${m}\\cdot 10^{{{int(e)}}}$"
    return f"{x:.{digits}g}" if ax >= 1 else f"{x:.{digits}f}".rstrip("0").rstrip(".")


def geomean(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def text_lines(s, width=95):
    return sum(max(1, math.ceil(len(p) / width)) for p in str(s or "").split("\n")) if s else 0


# ---------------------------------------------------------------- model
class Session:
    def __init__(self, d):
        self.title = d.get("title", "Agentic Algorithm Engineering Report")
        self.subtitle = d.get("subtitle", "")
        self.target = d.get("target", "")
        self.metric = d.get("metric", "metric")
        self.unit = d.get("unit", "")
        self.lower = d.get("direction", "lower") == "lower"
        self.resource = d.get("resource", "")
        self.machine = d.get("machine", "")
        self.branch = d.get("branch", "")
        self.date = d.get("date", "")
        self.summary = d.get("summary", "")

    def better(self, a, b):
        """True if metric value a is strictly better than b."""
        return a < b if self.lower else a > b

    def gain(self, old, new):
        """Improvement factor (>1 means better), independent of direction."""
        if not isinstance(old, (int, float)) or not isinstance(new, (int, float)) or old <= 0 or new <= 0:
            return None
        return old / new if self.lower else new / old


def load(report_dir):
    s = Session(json.loads((report_dir / "session.json").read_text()))
    exps = []
    for d in sorted((report_dir / "experiments").glob("*/")):
        f = d / "meta.json"
        if not f.exists():
            continue
        m = json.loads(f.read_text())
        m.setdefault("exp", int(re.sub(r"\D", "", d.name) or 0))
        m["dir"] = d
        meas = m.get("measurements") or []
        if m.get("metric") is None and meas:
            m["metric"] = geomean([r.get("value") for r in meas])
        patch = d / "change.patch"
        if patch.exists() and m.get("status") != "baseline":
            m["stat"] = diffstat(clean_diff(patch.read_text(errors="replace")))
        exps.append(m)
    exps.sort(key=lambda m: m["exp"])
    return s, exps


def annotate(s, exps):
    """Attach baseline / previous-best reference values and best-so-far to every experiment."""
    base, best = None, None
    for m in exps:
        st = m.get("status", "discard")
        m["ref_base"], m["ref_best"] = base, best
        ok = st in ("baseline", "keep") and m.get("metric") is not None
        if st == "baseline" and base is None and ok:
            base = best = m
        elif st == "keep" and ok:
            best = m
        m["best_after"] = best["metric"] if best else None
    return base, best


# ---------------------------------------------------------------- pieces
BADGE = {"keep": r"\keep", "discard": r"\discard", "crash": r"\crash", "baseline": r"\baseline"}
VCOLOR = {"keep": "safe", "discard": "neutral", "crash": "unsafe", "baseline": "accent"}


def label(m):
    return f"E{m['exp']:03d}"


def short_title(m, n=70):
    t = m.get("title") or m.get("hypothesis") or ""
    return t if len(t) <= n else t[: n - 3].rsplit(" ", 1)[0] + "..."


def write_session(s, out):
    out.write_text(
        f"\\newcommand{{\\ReportTitle}}{{{tex(s.title)}}}\n"
        f"\\newcommand{{\\ReportSubtitle}}{{{tex(s.subtitle)}}}\n")


def write_summary(s, exps, base, best, out):
    counts = {k: sum(1 for m in exps if m.get("status") == k) for k in ("keep", "discard", "crash")}
    tested = counts["keep"] + counts["discard"] + counts["crash"]
    g = s.gain(base["metric"], best["metric"]) if base and best else None
    unit = f" {tex(s.unit)}" if s.unit else ""
    arrow = "lower is better" if s.lower else "higher is better"
    L = [r"\section*{Summary}", r"\begin{summarybox}"]
    if base and best:
        L.append(f"\\textbf{{{tex(s.metric)}}} ({arrow}): baseline {num(base['metric'])}{unit} "
                 f"$\\rightarrow$ best {num(best['metric'])}{unit}"
                 + (f", an improvement by a factor of \\textbf{{{g:.3f}}}" if g else "") + ".\\par\\medskip")
    L.append(f"{tested} hypotheses tested: {counts['keep']} kept, {counts['discard']} discarded, "
             f"{counts['crash']} crashed. Accepted changes are stored as {counts['keep']} numbered patches in "
             r"\texttt{patches/} (Section~\ref{sec:accepted}).")
    if s.summary:
        L.append(r"\par\medskip " + tex(s.summary))
    L.append(r"\end{summarybox}")
    info = [("Target", s.target), ("Branch", s.branch), ("Machine", s.machine), ("Date", s.date)]
    info = [(k, v) for k, v in info if v]
    if info:
        L.append(r"{\small\begin{tabularx}{\linewidth}{@{}l X@{}}")
        L += [f"{k}: & {tex(v)}\\\\" for k, v in info]
        L.append(r"\end{tabularx}}")
    L.append(r"\subsection*{Contents (one page per hypothesis)}")
    scale = stat_scale(exps)
    L.append(r"{\small\begin{tabularx}{\linewidth}{@{}l X l r r l r@{}}")
    L.append(r"\toprule Exp & Hypothesis & Status & " + tex(s.metric) + " & " + STAT_HEAD + r" & Page\\\midrule")
    for m in exps:
        L.append(f"\\hyperref[exp:{m['exp']}]{{{label(m)}}} & {tex(short_title(m, 55))} & "
                 f"{BADGE.get(m.get('status'), '')} & {num(m.get('metric'))} & {stat_cells(m, scale)} & "
                 f"\\pageref{{exp:{m['exp']}}}\\\\")
    L.append(r"\bottomrule\end{tabularx}}")
    L.append(r"\par{\footnotesize\color{ink!80}" + STAT_NOTE + "}")
    out.write_text("\n".join(L) + "\n")


def write_trajectory(s, exps, gen):
    pts = {"keep": [], "discard": [], "baseline": []}
    best = []
    patch_no = 0
    for m in exps:
        st = m.get("status")
        if st == "keep":
            patch_no += 1
        if m.get("metric") is not None and st in pts:
            pts[st].append((m["exp"], m["metric"], f"P{patch_no}" if st == "keep" else ""))
        if m.get("best_after") is not None:
            best.append((m["exp"], m["best_after"]))
    for k, rows in pts.items():
        (gen / f"traj_{k}.dat").write_text("x y lab\n" + "".join(f"{x} {y} {l or '-'}\n" for x, y, l in rows))
    (gen / "traj_best.dat").write_text("x y\n" + "".join(f"{x} {y}\n" for x, y in best))
    crashes = sum(1 for m in exps if m.get("status") == "crash")
    ylab = tex(s.metric) + (f" [{tex(s.unit)}]" if s.unit else "")
    L = [r"\begin{center}\begin{tikzpicture}",
         r"\begin{axis}[width=0.95\linewidth,height=8.5cm,axis lines=left,xlabel={experiment},ylabel={" + ylab + "},",
         r"  tick label style={font=\small\color{ink!70}},label style={font=\small\color{ink}},",
         r"  axis line style={ink!50},major tick style={ink!50},ymajorgrids,grid style={ink!10},",
         r"  legend style={draw=none,fill=none,font=\small,at={(0.5,1.02)},anchor=south,legend columns=-1,"
         r"/tikz/every even column/.append style={column sep=10pt}},clip=false,",
         r"  xmin=0.5,enlarge y limits=0.08,xtick distance=" + str(max(1, math.ceil(len(exps) / 20))) + "]"]
    if best:
        L.append(r"\addplot[const plot mark left,accent,line width=1.2pt] table[x=x,y=y] {generated/traj_best.dat};")
        L.append(r"\addlegendentry{best so far}")
    style = {"baseline": r"only marks,mark=square*,mark size=3pt,accent,mark options={draw=white,line width=0.6pt}",
             "keep": r"only marks,mark=*,mark size=3pt,safe,mark options={draw=white,line width=0.6pt},"
                     r"nodes near coords,point meta=explicit symbolic,"
                     r"every node near coord/.append style={font=\scriptsize\bfseries\color{ink},anchor=south,yshift=1pt}",
             "discard": r"only marks,mark=o,mark size=2.6pt,neutral,line width=0.7pt"}
    names = {"baseline": "baseline", "keep": "kept (patch number)", "discard": "discarded"}
    for k in ("baseline", "keep", "discard"):
        if pts[k]:
            meta = ",meta=lab" if k == "keep" else ""
            L.append(f"\\addplot[{style[k]}] table[x=x,y=y{meta}] {{generated/traj_{k}.dat}};")
            L.append(f"\\addlegendentry{{{names[k]}}}")
    L += [r"\end{axis}\end{tikzpicture}\end{center}"]
    note = ("Every tested hypothesis is one point; the step line is the best result accepted so far. "
            "Labels P$i$ give the number of the patch in \\texttt{patches/} that a kept change produced.")
    if crashes:
        note += f" {crashes} crashed experiment{'s are' if crashes > 1 else ' is'} not plotted."
    L.append(r"{\small\color{ink!80}" + note + "}")
    # step table: what the trajectory went through
    L.append(r"\subsection*{Course of the session}")
    L.append(r"{\small\begin{tabularx}{\linewidth}{@{}l l X r r@{}}")
    L.append(r"\toprule Exp & Status & Hypothesis & " + tex(s.metric) + r" & best\\\midrule")
    for m in exps:
        L.append(f"{label(m)} & {BADGE.get(m.get('status'), '')} & {tex(short_title(m, 60))} & "
                 f"{num(m.get('metric'))} & {num(m.get('best_after'))}\\\\")
    L.append(r"\bottomrule\end{tabularx}}")
    (gen / "trajectory.tex").write_text("\n".join(L) + "\n")


def write_accepted(s, exps, base, gen):
    kept = [m for m in exps if m.get("status") == "keep"]
    L = []
    if not kept:
        L.append(r"No change has been accepted yet.")
    else:
        L.append(r"Applying the patches in order to the baseline commit reproduces the best version:"
                 r"\par\smallskip\qquad\texttt{git am patches/*.patch}\par\smallskip")
        scale = stat_scale(exps)
        L.append(r"{\small\begin{tabularx}{\linewidth}{@{}l l X r r r r l@{}}")
        L.append(r"\toprule Patch & Exp & Change & " + tex(s.metric) + r" & step & total & " + STAT_HEAD
                 + r"\\\midrule")
        prev = base
        for i, m in enumerate(kept, 1):
            step = s.gain(prev["metric"], m["metric"]) if prev else None
            tot = s.gain(base["metric"], m["metric"]) if base else None
            pname = Path(m.get("patch") or f"{i:04d}").name
            # no backslash inside the braces of an f-string: Python before 3.12 rejects it
            step, tot = ("--" if g is None else f"{g:.3f}$\\times$" for g in (step, tot))
            L.append(f"\\texttt{{{esc(pname[:4])}}} & \\hyperref[exp:{m['exp']}]{{{label(m)}}} & "
                     f"{tex(short_title(m, 60))} & {num(m['metric'])} & "
                     f"{step} & {tot} & {stat_cells(m, scale)}\\\\")
            prev = m
        L.append(r"\bottomrule\end{tabularx}}")
        L.append(r"\par{\small\color{ink!80}\emph{step}: improvement factor over the previous best; "
                 r"\emph{total}: over the baseline. " + STAT_NOTE + "}")
    (gen / "accepted.tex").write_text("\n".join(L) + "\n")


# Common non-ASCII characters in source code and comments, mapped to ASCII stand-ins so that
# pdflatex can set them in the diff listings. Anything else still becomes "?".
ASCII_MAP = {"\u2014": "--", "\u2013": "-", "\u2212": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
             "\u2026": "...", "\u2192": "->", "\u2190": "<-", "\u00b5": "u", "\u03bc": "u", "\u00d7": "x",
             "\u2264": "<=", "\u2265": ">=", "\u2260": "!=", "\u00a0": " "}


def clean_diff(text):
    """Drop the commit header of `git show`, keep only the diff, and make it pdflatex-safe."""
    i = text.find("diff --git")
    text = text[i:] if i >= 0 else text
    text = "".join(ASCII_MAP.get(c, c) for c in text)
    return "".join(c if (32 <= ord(c) < 127 or c in "\n\t") else "?" for c in text)


def diffstat(diff):
    files, add, rem, hunk = set(), 0, 0, False
    for ln in diff.splitlines():
        if ln.startswith("diff --git"):
            files.add(ln.split(" b/")[-1])
            hunk = False
        elif ln.startswith("@@"):
            hunk = True
        elif hunk and ln.startswith("+"):
            add += 1
        elif hunk and ln.startswith("-"):
            rem += 1
    return files, add, rem


BAR_WIDTH = 1.5  # cm, length of the diffstat bar of the largest change in the session


def stat_bar(m, scale):
    """Lines changed as a bar on a log scale relative to the largest change (green added, red removed)."""
    files, add, rem = m["stat"]
    n = add + rem
    w = BAR_WIDTH * math.log1p(n) / scale if scale else 0
    wa, wr = (w * add / n, w * rem / n) if n else (0, 0)
    bar = (f"\\textcolor{{safe!75}}{{\\rule{{{wa:.3f}cm}}{{1.3ex}}}}"
           f"\\textcolor{{unsafe!70}}{{\\rule{{{wr:.3f}cm}}{{1.3ex}}}}"
           f"\\textcolor{{ink!10}}{{\\rule{{{BAR_WIDTH - wa - wr:.3f}cm}}{{1.3ex}}}}")
    return f"\\makebox[{BAR_WIDTH}cm][l]{{{bar}}}"


def stat_cells(m, scale):
    """Two table cells: files touched, and lines changed with its bar."""
    if not m.get("stat"):
        return r"\textcolor{ink!40}{--} & \textcolor{ink!40}{--}"
    files, add, rem = m["stat"]
    return f"{len(files)} & {stat_bar(m, scale)}\\hspace{{0.5em}}\\makebox[2.4em][r]{{{add + rem}}}"


def stat_scale(exps):
    return max((math.log1p(m["stat"][1] + m["stat"][2]) for m in exps if m.get("stat")), default=0)


STAT_HEAD = r"Files & \multicolumn{1}{l}{Lines changed}"
STAT_NOTE = (r"\emph{Files}: files touched; \emph{lines changed}: added plus removed lines of the patch, "
             r"bar on a log scale relative to the largest change of the session "
             r"(\textcolor{safe}{added}, \textcolor{unsafe}{removed}).")


def measurement_table(s, m):
    rows = m.get("measurements") or []
    base = {r["input"]: r.get("value") for r in (m["ref_base"] or {}).get("measurements") or []}
    best = {r["input"]: r.get("value") for r in (m["ref_best"] or {}).get("measurements") or []}
    L = [r"{\small\begin{tabularx}{\linewidth}{@{}X r r r r@{}}",
         r"\toprule Input & baseline & previous best & this & vs.\ best\\\midrule"]

    def row(name, b, p, v, bold=False):
        g = s.gain(p, v)
        if g is None:
            d = "--"
        else:  # relative change of the metric itself, coloured by whether it is an improvement
            col = "safe" if g > 1 else ("unsafe" if g < 1 else "ink")
            d = f"\\textcolor{{{col}}}{{{(v - p) / p * 100:+.1f}\\,\\%}}"
        f = (lambda x: r"\textbf{" + x + "}") if bold else (lambda x: x)
        return f"{f(name)} & {f(num(b))} & {f(num(p))} & {f(num(v))} & {d}\\\\"

    shown = rows[:TABLE_MAX_ROWS]
    for r in shown:
        L.append(row(tex(r["input"]), base.get(r["input"]), best.get(r["input"]), r.get("value")))
    if len(rows) > len(shown):
        L.append(f"\\multicolumn{{5}}{{@{{}}l}}{{\\emph{{\\dots\\ {len(rows) - len(shown)} more inputs in "
                 f"\\texttt{{measurements}} of \\texttt{{meta.json}}}}}}\\\\")
    if rows:
        L.append(r"\midrule")
    L.append(row("geometric mean" if rows else tex(s.metric),
                 (m["ref_base"] or {}).get("metric"), (m["ref_best"] or {}).get("metric"), m.get("metric"), True))
    L.append(r"\bottomrule\end{tabularx}}")
    if m.get("resource") is not None and s.resource:
        L.append(f"\\par{{\\small Peak {tex(s.resource)}: {num(m['resource'])}}}")
    return "\n".join(L), len(shown) + 4


def write_experiments(s, exps, gen):
    ddir = gen / "diffs"
    ddir.mkdir(exist_ok=True)
    L = []
    patch_no = 0
    scale = stat_scale(exps)
    for i, m in enumerate(exps):
        st = m.get("status", "discard")
        if st == "keep":
            patch_no += 1
        L.append(r"\clearpage")
        if i == 0:
            L.append(r"\section{Experiments}\label{sec:experiments}")
        head = [f"commit \\texttt{{{esc(m.get('commit', '--'))}}}"]
        if st == "keep":
            head.append(f"patch \\texttt{{{esc(Path(m.get('patch') or f'{patch_no:04d}').name)}}}")
        L.append(f"\\subsection*{{{label(m)}\\ \\ {tex(m.get('title') or short_title(m))}}}\\label{{exp:{m['exp']}}}")
        L.append(f"\\addcontentsline{{toc}}{{subsection}}{{{label(m)}}}")
        head = " \\textperiodcentered\\ ".join(head)
        L.append(f"{BADGE.get(st, '')}\\hfill{{\\small\\color{{ink!70}}{head}}}\\par")
        used = 4
        L.append(r"\begin{hypbox}\small\textbf{Hypothesis.} " + tex(m.get("hypothesis")) + r"\end{hypbox}")
        used += text_lines(m.get("hypothesis")) + 2
        for key, name in (("intuition", "Intuition"), ("prediction", "Prediction")):
            if m.get(key):
                L.append(f"{{\\small\\textbf{{{name}.}} {tex(m[key])}}}\\par")
                used += text_lines(m[key])
        if st != "crash" or m.get("measurements"):
            L.append(r"\par\smallskip{\bfseries\color{ink}Measurements}\par")
            tab, n = measurement_table(s, m)
            L.append(tab)
            used += n + 1
        verdict = m.get("verdict", "")
        refl = m.get("reflection", "")
        if verdict or refl:
            L.append(f"\\begin{{verdictbox}}{{{VCOLOR.get(st, 'neutral')}}}\\small")
            if verdict:
                L.append(r"\textbf{Verdict.} " + tex(verdict))
            if refl:
                L.append((r"\par\smallskip" if verdict else "") + r"\textbf{Reflection.} " + tex(refl))
            L.append(r"\end{verdictbox}")
            used += text_lines(verdict) + text_lines(refl) + 4
        patch = m["dir"] / "change.patch"
        if patch.exists() and st != "baseline":
            diff = clean_diff(patch.read_text(errors="replace"))
            files, add, rem = m.get("stat") or diffstat(diff)
            lines = diff.rstrip("\n").split("\n")
            # the diff comes last and is the only part that is truncated, so the page never overflows
            budget = max(DIFF_MIN_LINES, int((PAGE_LINES - used - 4) * DIFF_LINES_PER_TEXT_LINE))
            shown, cost = [], 0
            for ln in lines:
                cost += max(1, math.ceil(len(ln.expandtabs(4)) / DIFF_WIDTH))
                if cost > budget - 1:
                    break
                shown.append(ln)
            if len(shown) < len(lines):
                shown.append(f"... {len(lines) - len(shown)} more lines, see experiments/{m['dir'].name}/change.patch")
            fn = ddir / f"{m['exp']:03d}.diff"
            fn.write_text("\n".join(shown) + "\n")
            bar = stat_bar(m, scale) if m.get("stat") else ""
            L.append(r"\par\smallskip{\bfseries\color{ink}Code changes}\hfill"
                     f"{{\\small\\color{{ink!70}}{len(files)} file{'s' if len(files) != 1 else ''} touched"
                     f" \\textperiodcentered\\ {add + rem} line{'s' if add + rem != 1 else ''} changed "
                     f"(\\textcolor{{safe}}{{+{add}}}\\,\\textcolor{{unsafe}}{{$-${rem}}})"
                     f"\\hspace{{0.6em}}{bar}}}\\par")
            L.append(f"\\lstinputlisting{{generated/diffs/{fn.name}}}")
    (gen / "experiments.tex").write_text("\n".join(L) + "\n")


# ---------------------------------------------------------------- HTML (needs no LaTeX)
HTML_DIFF_MAX_LINES = 400  # diff lines shown per experiment in the HTML report
CSS = """
:root{--ink:#1F2937;--accent:#1D4ED8;--safe:#047857;--unsafe:#B91C1C;--neutral:#6B7280;--soft:#F3F4F6}
body{font:15px/1.5 Georgia,'Libertinus Serif',serif;color:var(--ink);max-width:62rem;margin:2rem auto;padding:0 1.2rem}
h1{font-size:1.9rem;margin:.2rem 0;text-align:center}.sub{text-align:center;font-size:1.15rem;margin:.2rem 0 .6rem}
.rule{border-top:2px solid var(--accent)}h2{color:var(--accent);margin-top:2.5rem}h3{margin:.3rem 0}
table{border-collapse:collapse;width:100%;font-size:.88rem;margin:.5rem 0}
th,td{padding:.15rem .5rem;text-align:left;vertical-align:top}td.r,th.r{text-align:right;white-space:nowrap}
thead tr{border-top:1.5px solid var(--ink);border-bottom:1px solid var(--ink)}tbody{border-bottom:1.5px solid var(--ink)}
tr.mean{border-top:1px solid var(--ink);font-weight:bold}table.info{width:auto}.info tbody{border:0}.info td{padding:0 .8rem 0 0}.box p,.verdict p{margin:.25rem 0}
.box{background:var(--soft);border:1px solid #d1d5db;border-radius:3px;padding:.5rem .8rem;margin:.6rem 0}
.verdict{border-radius:3px;padding:.5rem .8rem;margin:.6rem 0;border:1px solid}
.note{font-size:.85rem;color:#4b5563}code,pre{font-family:ui-monospace,Menlo,Consolas,monospace}code{font-size:.9em}
.badge{display:inline-block;font:bold .7rem sans-serif;padding:.05rem .35rem;border:1px solid;border-radius:3px}
.keep{color:var(--safe);background:#04785712}.discard{color:var(--neutral);background:#6B728012}
.crash{color:var(--unsafe);background:#B91C1C12}.baseline{color:var(--accent);background:#1D4ED812}
.pos{color:var(--safe)}.neg{color:var(--unsafe)}.bar{display:inline-block;height:.8em;vertical-align:middle}
.exp{border-top:1px solid #d1d5db;margin-top:2rem;padding-top:.5rem}.meta{float:right;font-size:.85rem;color:#4b5563}
pre{font-size:.75rem;background:#F3F4F699;border:1px solid #e5e7eb;padding:.4rem;white-space:pre-wrap;word-break:break-all}
pre .a{color:#036649}pre .d{color:var(--unsafe)}pre .h{color:var(--accent)}a{color:var(--accent)}
footer{margin-top:3rem;font-size:.8rem;color:#4b5563}
"""
HCOLOR = {"keep": "#047857", "discard": "#6B7280", "crash": "#B91C1C", "baseline": "#1D4ED8"}


def h(s):
    return html.escape(str(s), quote=True)


MATH_SYM = {"times": "×", "cdot": "·", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "approx": "≈",
            "rightarrow": "→", "to": "→", "infty": "∞", "pm": "±", "ne": "≠", "neq": "≠"}


def htxt(s):
    """Plain text to HTML: `code` becomes <code>, $math$ is shown without the dollars."""
    out = []
    for part in re.split(r"(`[^`]*`|\$[^$]+\$)", str(s or "")):
        if part.startswith("`") and part.endswith("`") and len(part) > 1:
            out.append("<code>" + h(part[1:-1]) + "</code>")
        elif part.startswith("$") and part.endswith("$") and len(part) > 1:
            m = re.sub(r"\\([A-Za-z]+)", lambda c: MATH_SYM.get(c[1], f" {c[1]} "), part[1:-1])
            m = re.sub(r"[{}]", "", re.sub(r"([_^])\{([^{}]*)\}", r"\1\2", h(re.sub(r" +", " ", m).strip())))
            m = re.sub(r"\^(-?\w+)", r"<sup>\1</sup>", re.sub(r"_(\w+)", r"<sub>\1</sub>", m))
            out.append("<i>" + m + "</i>")
        else:
            out.append(h(part).replace("-&gt;", "→"))
    return "".join(out)


def hnum(x, digits=4):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "–"
    if isinstance(x, str):
        return htxt(x)
    ax = abs(x)
    if ax != 0 and (ax >= 1e6 or ax < 1e-3):
        m, e = f"{x:.3e}".split("e")
        return f"{m}·10<sup>{int(e)}</sup>"
    return f"{x:.{digits}g}" if ax >= 1 else f"{x:.{digits}f}".rstrip("0").rstrip(".")


def hbadge(st):
    return f'<span class="badge {h(st)}">{h(str(st).upper())}</span>' if st in HCOLOR else ""


def hlink(m):
    return f'<a href="#exp{m["exp"]}">{label(m)}</a>'


def hstat(m, scale, px=90):
    """Two table cells: files touched, and lines changed with a log-scale bar (as in the PDF)."""
    if not m.get("stat"):
        return '<td class="r">–</td><td class="r">–</td>'
    files, add, rem = m["stat"]
    n = add + rem
    w = px * math.log1p(n) / scale if scale else 0
    wa, wr = (w * add / n, w * rem / n) if n else (0, 0)
    bar = (f'<span class="bar" style="width:{wa:.1f}px;background:#047857bf"></span>'
           f'<span class="bar" style="width:{wr:.1f}px;background:#B91C1Cb3"></span>'
           f'<span class="bar" style="width:{px - wa - wr:.1f}px;background:#1F29371a"></span>')
    return f'<td class="r">{len(files)}</td><td class="r">{bar} {n}</td>'


HSTAT_NOTE = ('<i>Files</i>: files touched; <i>lines changed</i>: added plus removed lines of the patch, bar on a '
              'log scale relative to the largest change of the session (<span class="pos">added</span>, '
              '<span class="neg">removed</span>).')


def nice_ticks(lo, hi, n=6):
    step = 10 ** math.floor(math.log10((hi - lo) / n))
    for f in (1, 2, 2.5, 5, 10):
        if (hi - lo) / (step * f) <= n:
            step *= f
            break
    t = math.ceil(lo / step) * step
    ticks = []
    while t <= hi + 1e-12 * step:
        ticks.append(t)
        t += step
    return ticks


def html_trajectory(s, exps):
    pts, best, patch_no = [], [], 0
    for m in exps:
        st = m.get("status")
        if st == "keep":
            patch_no += 1
        if m.get("metric") is not None and st in ("keep", "discard", "baseline"):
            pts.append((m["exp"], m["metric"], st, f"P{patch_no}" if st == "keep" else ""))
        if m.get("best_after") is not None:
            best.append((m["exp"], m["best_after"]))
    if not pts:
        return "<p>No measurements yet.</p>"
    W, H, L, R, T, B = 900, 380, 70, 20, 30, 45
    xs = [p[0] for p in pts] + [x for x, _ in best]
    ys = [p[1] for p in pts] + [y for _, y in best]
    x0, x1 = 0.5, max(xs) + 0.5
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1
    lo, hi = lo - pad, hi + pad
    X = lambda x: L + (x - x0) / (x1 - x0) * (W - L - R)
    Y = lambda y: T + (hi - y) / (hi - lo) * (H - T - B)
    o = [f'<svg viewBox="0 0 {W} {H}" width="100%" font-family="sans-serif" font-size="12" fill="#1F2937">']
    for t in nice_ticks(lo, hi):
        o.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="#1F29371a"/>'
                 f'<text x="{L - 6}" y="{Y(t) + 4:.1f}" text-anchor="end" fill="#1F2937b3">{t:.6g}</text>')
    xstep = max(1, math.ceil(len(exps) / 20))
    for t in range(xstep, int(x1) + 1, xstep):
        o.append(f'<text x="{X(t):.1f}" y="{H - B + 16}" text-anchor="middle" fill="#1F2937b3">{t}</text>')
    o.append(f'<path d="M{L} {T}V{H - B}H{W - R}" fill="none" stroke="#1F293780"/>')
    o.append(f'<text x="{(L + W - R) / 2}" y="{H - 8}" text-anchor="middle">experiment</text>')
    ylab = h(s.metric) + (f" [{h(s.unit)}]" if s.unit else "")
    o.append(f'<text transform="translate(16 {(T + H - B) / 2}) rotate(-90)" text-anchor="middle">{ylab}</text>')
    if best:
        d = f"M{X(best[0][0]):.1f} {Y(best[0][1]):.1f}"
        for (_, ya), (xb, yb) in zip(best, best[1:]):
            d += f"H{X(xb):.1f}V{Y(yb):.1f}"
        o.append(f'<path d="{d}" fill="none" stroke="#1D4ED8" stroke-width="2"/>')
    for x, y, st, lab in pts:
        cx, cy = X(x), Y(y)
        if st == "baseline":
            o.append(f'<rect x="{cx - 5:.1f}" y="{cy - 5:.1f}" width="10" height="10" fill="#1D4ED8" stroke="#fff"/>')
        elif st == "keep":
            o.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="#047857" stroke="#fff"/>'
                     f'<text x="{cx - 4:.1f}" y="{cy - 9:.1f}" text-anchor="end" font-size="10" '
                     f'font-weight="bold">{lab}</text>')
        else:
            o.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.3" fill="none" stroke="#6B7280" stroke-width="1.2"/>')
    legend = [("#1D4ED8", "best so far"), ("#1D4ED8", "baseline"), ("#047857", "kept (patch number)"),
              ("#6B7280", "discarded")]
    lx = L + 120
    for i, (c, t) in enumerate(legend):
        sym = (f'<line x1="{lx}" x2="{lx + 16}" y1="12" y2="12" stroke="{c}" stroke-width="2"/>' if i == 0 else
               f'<rect x="{lx + 3.5}" y="7.5" width="9" height="9" fill="{c}"/>' if i == 1 else
               f'<circle cx="{lx + 8}" cy="12" r="4.5" fill="{c if i < 3 else "none"}" stroke="{c}"/>')
        o.append(sym + f'<text x="{lx + 22}" y="16">{t}</text>')
        lx += 40 + 7 * len(t)
    o.append("</svg>")
    crashes = sum(1 for m in exps if m.get("status") == "crash")
    note = ("Every tested hypothesis is one point; the step line is the best result accepted so far. "
            "Labels P<i>i</i> give the number of the patch in <code>patches/</code> that a kept change produced.")
    if crashes:
        note += f" {crashes} crashed experiment{'s are' if crashes > 1 else ' is'} not plotted."
    return "\n".join(o) + f'\n<p class="note">{note}</p>'


def html_measurements(s, m):
    rows = m.get("measurements") or []
    base = {r["input"]: r.get("value") for r in (m["ref_base"] or {}).get("measurements") or []}
    best = {r["input"]: r.get("value") for r in (m["ref_best"] or {}).get("measurements") or []}

    def row(name, b, p, v, cls=""):
        g = s.gain(p, v)
        d = "–" if g is None else (f'<span class="{"pos" if g > 1 else "neg" if g < 1 else ""}">'
                                   f'{(v - p) / p * 100:+.1f}&#8239;%</span>')
        return (f'<tr class="{cls}"><td>{name}</td><td class="r">{hnum(b)}</td><td class="r">{hnum(p)}</td>'
                f'<td class="r">{hnum(v)}</td><td class="r">{d}</td></tr>')

    L = ['<table><thead><tr><th>Input</th><th class="r">baseline</th><th class="r">previous best</th>'
         '<th class="r">this</th><th class="r">vs. best</th></tr></thead><tbody>']
    L += [row(htxt(r["input"]), base.get(r["input"]), best.get(r["input"]), r.get("value")) for r in rows]
    L.append(row("geometric mean" if rows else htxt(s.metric), (m["ref_base"] or {}).get("metric"),
                 (m["ref_best"] or {}).get("metric"), m.get("metric"), "mean" if rows else ""))
    L.append("</tbody></table>")
    if m.get("resource") is not None and s.resource:
        L.append(f'<p class="note">Peak {htxt(s.resource)}: {hnum(m["resource"])}</p>')
    return "\n".join(L)


def html_diff(diff, m):
    lines = diff.rstrip("\n").split("\n")
    shown = lines[:HTML_DIFF_MAX_LINES]
    out = []
    for ln in shown:
        cls = "h" if ln.startswith("@@") else "a" if ln.startswith("+") else "d" if ln.startswith("-") else ""
        out.append(f'<span class="{cls}">{h(ln)}</span>' if cls else h(ln))
    if len(lines) > len(shown):
        out.append(f"... {len(lines) - len(shown)} more lines, see experiments/{h(m['dir'].name)}/change.patch")
    return "<pre>" + "\n".join(out) + "</pre>"


def write_html(s, exps, base, best, out):
    scale = stat_scale(exps)
    counts = {k: sum(1 for m in exps if m.get("status") == k) for k in ("keep", "discard", "crash")}
    tested = sum(counts.values())
    g = s.gain(base["metric"], best["metric"]) if base and best else None
    unit = f" {htxt(s.unit)}" if s.unit else ""
    stat_head = '<th class="r">Files</th><th class="r">Lines changed</th>'
    P = [f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>{h(s.title)}</title>'
         f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head><body>',
         f'<div class="rule"></div><h1>{htxt(s.title)}</h1><p class="sub">{htxt(s.subtitle)}</p><div class="rule"></div>',
         "<h2>Summary</h2><div class=\"box\">"]
    if base and best:
        P.append(f"<p><b>{htxt(s.metric)}</b> ({'lower' if s.lower else 'higher'} is better): baseline "
                 f"{hnum(base['metric'])}{unit} → best {hnum(best['metric'])}{unit}"
                 + (f", an improvement by a factor of <b>{g:.3f}</b>" if g else "") + ".</p>")
    P.append(f"<p>{tested} hypotheses tested: {counts['keep']} kept, {counts['discard']} discarded, "
             f"{counts['crash']} crashed. Accepted changes are stored as {counts['keep']} numbered patches in "
             f'<code>patches/</code> (<a href="#accepted">Accepted changes</a>).</p>')
    if s.summary:
        P.append(f"<p>{htxt(s.summary)}</p>")
    P.append("</div>")
    info = [(k, v) for k, v in (("Target", s.target), ("Branch", s.branch), ("Machine", s.machine),
                                ("Date", s.date)) if v]
    if info:
        P.append('<table class="info">' + "".join(f"<tr><td>{k}:</td><td>{htxt(v)}</td></tr>" for k, v in info)
                 + "</table>")
    P.append(f'<h3>Contents (one section per hypothesis)</h3><table><thead><tr><th>Exp</th><th>Hypothesis</th>'
             f'<th>Status</th><th class="r">{htxt(s.metric)}</th>{stat_head}</tr></thead><tbody>')
    P += [f"<tr><td>{hlink(m)}</td><td>{htxt(short_title(m, 55))}</td><td>{hbadge(m.get('status'))}</td>"
          f'<td class="r">{hnum(m.get("metric"))}</td>{hstat(m, scale)}</tr>' for m in exps]
    P.append(f'</tbody></table><p class="note">{HSTAT_NOTE}</p>')

    P.append('<h2 id="trajectory">Trajectory</h2>' + html_trajectory(s, exps))
    P.append(f'<h3>Course of the session</h3><table><thead><tr><th>Exp</th><th>Status</th><th>Hypothesis</th>'
             f'<th class="r">{htxt(s.metric)}</th><th class="r">best</th></tr></thead><tbody>')
    P += [f"<tr><td>{hlink(m)}</td><td>{hbadge(m.get('status'))}</td><td>{htxt(short_title(m, 60))}</td>"
          f'<td class="r">{hnum(m.get("metric"))}</td><td class="r">{hnum(m.get("best_after"))}</td></tr>'
          for m in exps]
    P.append("</tbody></table>")

    P.append('<h2 id="accepted">Accepted changes</h2>')
    kept = [m for m in exps if m.get("status") == "keep"]
    if not kept:
        P.append("<p>No change has been accepted yet.</p>")
    else:
        P.append("<p>Applying the patches in order to the baseline commit reproduces the best version: "
                 "<code>git am patches/*.patch</code></p>")
        P.append(f'<table><thead><tr><th>Patch</th><th>Exp</th><th>Change</th><th class="r">{htxt(s.metric)}</th>'
                 f'<th class="r">step</th><th class="r">total</th>{stat_head}</tr></thead><tbody>')
        prev = base
        for i, m in enumerate(kept, 1):
            step = s.gain(prev["metric"], m["metric"]) if prev else None
            tot = s.gain(base["metric"], m["metric"]) if base else None
            pname = Path(m.get("patch") or f"{i:04d}").name
            P.append(f"<tr><td><code>{h(pname[:4])}</code></td><td>{hlink(m)}</td><td>{htxt(short_title(m, 60))}"
                     f'</td><td class="r">{hnum(m["metric"])}</td>'
                     f'<td class="r">{"–" if step is None else f"{step:.3f}×"}</td>'
                     f'<td class="r">{"–" if tot is None else f"{tot:.3f}×"}</td>{hstat(m, scale)}</tr>')
            prev = m
        P.append('</tbody></table><p class="note"><i>step</i>: improvement factor over the previous best; '
                 f"<i>total</i>: over the baseline. {HSTAT_NOTE}</p>")

    P.append('<h2 id="experiments">Experiments</h2>')
    patch_no = 0
    for m in exps:
        st = m.get("status", "discard")
        if st == "keep":
            patch_no += 1
        head = [f"commit <code>{h(m.get('commit', '–'))}</code>"]
        if st == "keep":
            head.append(f"patch <code>{h(Path(m.get('patch') or f'{patch_no:04d}').name)}</code>")
        P.append(f'<section class="exp" id="exp{m["exp"]}"><span class="meta">{" · ".join(head)}</span>'
                 f"<h3>{label(m)}&ensp;{htxt(m.get('title') or short_title(m))}</h3>{hbadge(st)}")
        P.append(f'<div class="box"><b>Hypothesis.</b> {htxt(m.get("hypothesis"))}</div>')
        for key, name in (("intuition", "Intuition"), ("prediction", "Prediction")):
            if m.get(key):
                P.append(f"<p><b>{name}.</b> {htxt(m[key])}</p>")
        if st != "crash" or m.get("measurements"):
            P.append("<p><b>Measurements</b></p>" + html_measurements(s, m))
        if m.get("verdict") or m.get("reflection"):
            c = HCOLOR.get(st, "#6B7280")
            P.append(f'<div class="verdict" style="border-color:{c}99;background:{c}0a">'
                     + (f"<p><b>Verdict.</b> {htxt(m['verdict'])}</p>" if m.get("verdict") else "")
                     + (f"<p><b>Reflection.</b> {htxt(m['reflection'])}</p>" if m.get("reflection") else "")
                     + "</div>")
        patch = m["dir"] / "change.patch"
        if patch.exists() and st != "baseline":
            diff = clean_diff(patch.read_text(errors="replace"))
            files, add, rem = m.get("stat") or diffstat(diff)
            P.append(f'<p><b>Code changes</b> <span class="note">{len(files)} file{"s" if len(files) != 1 else ""} '
                     f'touched · {add + rem} line{"s" if add + rem != 1 else ""} changed '
                     f'(<span class="pos">+{add}</span> <span class="neg">−{rem}</span>)</span></p>'
                     + html_diff(diff, m))
        P.append("</section>")
    P.append('<footer>This report was created using the Agentic Algorithm Engineering skill: '
             '<a href="https://github.com/CHSZLab/AgenticAlgorithmEngineering">'
             "https://github.com/CHSZLab/AgenticAlgorithmEngineering</a></footer></body></html>")
    out.write_text("\n".join(P) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- main
def main():
    report_dir = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent).resolve()
    tmpl = Path(__file__).resolve().parent / "report.tex"
    if not (report_dir / "report.tex").exists() and tmpl.exists():
        shutil.copy(tmpl, report_dir / "report.tex")
    gen = report_dir / "generated"
    gen.mkdir(exist_ok=True)
    s, exps = load(report_dir)
    base, best = annotate(s, exps)
    write_session(s, gen / "session.tex")
    write_summary(s, exps, base, best, gen / "summary.tex")
    write_trajectory(s, exps, gen)
    write_accepted(s, exps, base, gen)
    write_experiments(s, exps, gen)
    write_html(s, exps, base, best, report_dir / "report.html")
    print(f"report: {report_dir / 'report.html'} ({len(exps)} experiments)")
    if shutil.which("latexmk"):
        r = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", "report.tex"],
                           cwd=report_dir, capture_output=True, text=True)
        log = (report_dir / "report.log")
        warn = log.read_text(errors="replace").count("Overfull \\hbox") if log.exists() else 0
        print(f"report: {report_dir / 'report.pdf'} ({'ok' if r.returncode == 0 else 'LaTeX FAILED, see report.log'}, "
              f"{len(exps)} experiments, {warn} overfull hboxes)")
        sys.exit(r.returncode)
    print(f"latexmk not found: no PDF; report.html is complete, LaTeX sources are in {gen}")


if __name__ == "__main__":
    main()
