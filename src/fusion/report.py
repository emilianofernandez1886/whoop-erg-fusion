"""Build the HTML report: one self-contained file (plotly.js inlined, no internet needed).

Sample data -> reports/erg_fusion_report.html   (synthetic demo)
Real data   -> reports/my_data_report.html      (my own data, published by choice)

Both pages carry the same tab bar, so a reader can flip between the demo and
the real thing. Raw exports in data/raw are still never committed: only this
rendered report is published.

Sections: "Why this project, and why me" (the pitch, right under the title), "Start here" guide, KPI row, "What WHOOP can't see", same effort / more output
(the headline view), EF trend, strain vs work, pace vs HR by recovery, EF by
recovery band, decoupling (summary + per-piece detail), session table, the conclusion
(built from the numbers), limitations. Every chart degrades to a short
"not enough data yet" note instead of breaking when data is missing.

Design: WHOOP-inspired dark theme (no WHOOP logos, fonts or icons).
Colors are fixed per session type across every chart, and checked for
colour-blind safety with the dataviz validator. Recovery bands use
the status colours plus a distinct marker shape, so colour is never the only cue.
"""

from __future__ import annotations

import html
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

from fusion.build_db import DB_PATH
from fusion.paths import DATA_ROOT

IS_SAMPLE = DATA_ROOT.name == "sample"
REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_FILE, REAL_FILE = "erg_fusion_report.html", "my_data_report.html"
OUT_PATH = REPO_ROOT / "reports" / (SAMPLE_FILE if IS_SAMPLE else REAL_FILE)

# ---- theme -------------------------------------------------------------------
PAGE, SURFACE, INK, INK2, GRID, AXIS = "#0b0c0e", "#16191e", "#efefef", "#9c9c9c", "#262a31", "#474747"
TYPE_COLORS = {"steady": "#338ced", "intervals": "#e76624", "test": "#00a888", "other": "#8b919b"}
TYPE_ORDER = ["steady", "intervals", "test"]                   # 'other' is never compared
BANDS = {"green": ("#0aac23", "circle"), "yellow": ("#fbb315", "diamond"), "red": ("#dc3c3d", "triangle-down")}
DECOUPLING_THRESHOLD = 5.0
PLOT_CONFIG = {"displayModeBar": False, "responsive": True}
EARLIER_COLOR = "#8b919b"                                      # neutral grey: "before"
SAME_EFFORT_SQL = REPO_ROOT / "sql" / "analysis" / "08_same_effort_more_output.sql"


# ---- small helpers -------------------------------------------------------------
def fmt_pace(seconds: float) -> str:
    """112.3 -> '1:52.3'"""
    if pd.isna(seconds):
        return "–"
    m, s = divmod(float(seconds), 60)
    return f"{int(m)}:{s:04.1f}"


def fmt_num(x, spec: str = ".0f") -> str:
    """Format a number, or '–' when it's missing."""
    return "–" if x is None or pd.isna(x) else format(x, spec)


def fmt_date(d) -> str:
    return pd.Timestamp(d).strftime("%-d %b %Y")


def style(fig: go.Figure, height: int = 380) -> go.Figure:
    fig.update_layout(
        height=height, paper_bgcolor=SURFACE, plot_bgcolor=SURFACE,
        font=dict(family='system-ui, -apple-system, "Segoe UI", sans-serif', color=INK2, size=12),
        margin=dict(l=56, r=20, t=36, b=48),
        hoverlabel=dict(bgcolor=PAGE, bordercolor=AXIS, font=dict(color=INK, size=12)),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(color=INK2)),
    )
    fig.update_xaxes(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=INK2), title_font=dict(color=INK2))
    fig.update_yaxes(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=INK2), title_font=dict(color=INK2))
    return fig


def to_div(fig: go.Figure | None, empty_msg: str) -> str:
    if fig is None:
        return f'<div class="empty">{html.escape(empty_msg)}</div>'
    return fig.to_html(full_html=False, include_plotlyjs=False, config=PLOT_CONFIG)


# ---- data ------------------------------------------------------------------------
def load(con: duckdb.DuckDBPyConnection) -> dict[str, pd.DataFrame]:
    sessions = con.execute("""
        SELECT e.*, m.session_type, m.type_note, m.decoupling_pct, m.decoupling_note,
               m.ef_first_half, m.ef_second_half, m.decoupling_minutes,
               COALESCE(sm.matched, FALSE) AS matched
        FROM erg_sessions e
        JOIN session_metrics m USING (concept2_id)
        LEFT JOIN session_matches sm USING (concept2_id)
        WHERE e.keep
        ORDER BY e.start_utc
    """).df()
    fused = con.execute("SELECT * FROM v_erg_metrics ORDER BY start_utc").df()
    strokes = con.execute("""
        SELECT s.concept2_id, s.session_elapsed_s, s.watts, s.c2_hr
        FROM erg_strokes s JOIN session_metrics m USING (concept2_id)
        WHERE m.decoupling_note = 'ok' AND NOT s.is_rest_stroke AND s.watts IS NOT NULL AND s.c2_hr IS NOT NULL
        ORDER BY s.concept2_id, s.session_elapsed_s
    """).df()
    # The headline comparison lives in SQL (one source of truth); the report just draws it.
    same_effort = con.execute(SAME_EFFORT_SQL.read_text()).df()
    n_whoop = con.execute("SELECT count(*) FROM whoop_workouts").fetchone()[0]
    return {"sessions": sessions, "fused": fused, "strokes": strokes, "same_effort": same_effort, "n_whoop": n_whoop}


def first_vs_latest(values: pd.Series, k: int = 3) -> tuple[float, float] | None:
    """Mean of the first k vs. latest k values (time-ordered). None if fewer than 2 values."""
    v = values.dropna()
    if len(v) < 2:
        return None
    return v.head(k).mean(), v.tail(k).mean()


def same_effort_summary(se: pd.DataFrame) -> dict | None:
    """Pool the effort bands into one headline: watts change at matched heart rate.

    Each band's % change is weighted by how many sessions it holds, so a band
    with 17 sessions counts more than one with 4. None when no band qualifies.
    """
    if se.empty:
        return None
    n = se["n_earlier"] + se["n_recent"]
    return {
        "pct": float((se["pct_change"] * n).sum() / n.sum()),
        "watts": float((se["watts_change"] * n).sum() / n.sum()),
        "n_sessions": int(n.sum()),
        "n_bands": len(se),
        "hr_gap": float((se["hr_recent"] - se["hr_earlier"]).abs().max()),
        "thin": bool(se["thin"].any()),
        "first_day": se["first_day"].iloc[0],
        "midpoint": se["midpoint"].iloc[0],
    }


# ---- KPI row -----------------------------------------------------------------------
def kpi_tiles(sessions: pd.DataFrame, fused: pd.DataFrame, se: pd.DataFrame) -> str:
    tiles = []
    n_matched = int(sessions["matched"].sum())
    tiles.append(("Sessions analyzed", f"{len(sessions)}", f"{n_matched} matched to WHOOP"))
    tiles.append(("Total meters", f"{int(sessions['work_distance_m'].sum()):,}", f"since {fmt_date(sessions['session_date_local'].min())}"
                  if len(sessions) else ""))

    steady = fused[(fused["session_type"] == "steady") & fused["ef"].notna()]
    fl = first_vs_latest(steady["ef"])
    if fl:
        first, latest = fl
        caution = " · early days, n<6" if len(steady) < 6 else ""
        tiles.append(("Steady efficiency (W/bpm)", f"{latest:.2f}",
                      f"vs {first:.2f} at start ({100 * (latest / first - 1):+.1f}%){caution}"))
    else:
        tiles.append(("Steady efficiency (W/bpm)", "–", "needs 2+ steady sessions matched to WHOOP"))

    summ = same_effort_summary(se)
    if summ:
        tiles.append(("Same effort, more output", f"{summ['pct']:+.1f}%",
                      f"{summ['watts']:+.0f} W at the same heart rate" + (" · thin data" if summ["thin"] else "")))
    else:
        tiles.append(("Same effort, more output", "–", "needs steady sessions at similar HR, early and recent"))

    for dist, label in [(500, "Best 500m"), (2000, "Best 2k")]:
        tests = sessions[(sessions["session_type"] == "test") & (sessions["n_reps"] == 1) & (sessions["rep_distance_m"] == dist)]
        if tests.empty:
            tiles.append((label, "–", f"no {label[5:]} test logged yet"))
        else:
            best = tests.loc[tests["work_time_s"].idxmin()]
            tiles.append((label, fmt_pace(best["work_time_s"]),
                          f"{fmt_pace(best['pace_s_per_500m'])}/500m · {fmt_date(best['session_date_local'])}"))
    return "".join(
        f'<div class="tile"><div class="tile-label">{html.escape(a)}</div>'
        f'<div class="tile-value">{html.escape(b)}</div><div class="tile-sub">{html.escape(c)}</div></div>'
        for a, b, c in tiles)


# ---- charts -----------------------------------------------------------------------------
def fig_same_effort(fused: pd.DataFrame, se: pd.DataFrame) -> go.Figure | None:
    """The plateau test: one panel per heart-rate band, every steady session as a dot.

    Grey line = average watts in the earlier half of the block, blue = the recent half.
    Same heart rate in both, so the gap between the lines is fitness, not effort.
    The bands and averages come from sql/analysis/08; Python only places the dots.
    """
    if se.empty:
        return None
    steady = fused[(fused["session_type"] == "steady") & fused["ef"].notna()].copy()
    steady["hr_band_lo"] = (np.floor(steady["whoop_avg_hr"] / 5) * 5).astype(int)
    mid = pd.Timestamp(se["midpoint"].iloc[0])
    x0, x1 = pd.Timestamp(steady["session_date_local"].min()), pd.Timestamp(steady["session_date_local"].max())
    titles = [f"{r.hr_band_lo}–{r.hr_band_hi} bpm · avg HR {r.hr_earlier:.0f} → {r.hr_recent:.0f}"
              + (" · thin data" if r.thin else "") for r in se.itertuples()]
    fig = make_subplots(rows=len(se), cols=1, shared_xaxes=True, vertical_spacing=0.12, subplot_titles=titles)
    for i, r in enumerate(se.itertuples(), start=1):
        d = steady[steady["hr_band_lo"] == r.hr_band_lo]
        early = pd.to_datetime(d["session_date_local"]) < mid
        for mask, color, name, n in [(early, EARLIER_COLOR, "earlier", r.n_earlier), (~early, TYPE_COLORS["steady"], "recent", r.n_recent)]:
            dd = d[mask]
            fig.add_trace(go.Scatter(
                x=dd["session_date_local"], y=dd["avg_watts"], mode="markers", name=name,
                legendgroup=name, showlegend=(i == 1),
                marker=dict(size=9, color=color, line=dict(width=2, color=SURFACE)),
                customdata=np.stack([dd["description"], dd["whoop_avg_hr"]], axis=-1),
                hovertemplate="%{x|%-d %b %Y} · %{customdata[0]}<br><b>%{y:.0f} W</b> at %{customdata[1]} bpm<extra></extra>"),
                row=i, col=1)
        # the two averages as flat lines across their half of the block
        for (a, b), y, color, name, n in [((x0, mid), r.watts_earlier, EARLIER_COLOR, "earlier", r.n_earlier),
                                          ((mid, x1), r.watts_recent, TYPE_COLORS["steady"], "recent", r.n_recent)]:
            fig.add_trace(go.Scatter(
                x=[a, b], y=[y, y], mode="lines", name=f"{name} average", legendgroup=name, showlegend=False,
                line=dict(width=2, color=color, dash="dot" if name == "earlier" else "solid"),
                hovertemplate=f"{name} average {y:.0f} W (n={n})<extra></extra>"), row=i, col=1)
        fig.add_annotation(x=mid, y=r.watts_recent, text=f"<b>{r.watts_change:+.0f} W ({r.pct_change:+.1f}%)</b>",
                           xanchor="left", yanchor="bottom", yshift=4, xshift=4, showarrow=False,
                           font=dict(color=INK, size=13), row=i, col=1)
        fig.update_yaxes(title_text="avg watts", row=i, col=1)
    for a in fig.layout.annotations:
        if a.text and "bpm" in a.text:   # panel titles: primary ink, left-aligned
            a.update(font=dict(color=INK, size=13), x=0, xanchor="left")
    style(fig, height=250 * len(se) + 70)
    fig.update_layout(legend=dict(x=1, xanchor="right"))   # keep the legend clear of the left-aligned panel titles
    return fig


def fig_ef_trend(fused: pd.DataFrame) -> go.Figure | None:
    """EF over time, one panel per session type (EF is only comparable within a type)."""
    data = fused[fused["ef"].notna() & fused["session_type"].isin(TYPE_ORDER)]
    types = [t for t in TYPE_ORDER if t in set(data["session_type"])]
    if not types:
        return None
    fig = make_subplots(rows=len(types), cols=1, shared_xaxes=True, vertical_spacing=0.08,
                        subplot_titles=[f"{t} (n={int((data['session_type'] == t).sum())})" for t in types])
    for i, t in enumerate(types, start=1):
        d = data[data["session_type"] == t].sort_values("start_utc")
        color = TYPE_COLORS[t]
        fig.add_trace(go.Scatter(
            x=d["session_date_local"], y=d["ef"], mode="markers", name=t, showlegend=False,
            marker=dict(size=9, color=color, line=dict(width=2, color=SURFACE)),
            customdata=np.stack([d["description"], d["avg_watts"].round(), d["whoop_avg_hr"]], axis=-1),
            hovertemplate="%{x|%-d %b %Y}<br>%{customdata[0]}<br>%{customdata[1]} W at %{customdata[2]} bpm"
                          "<br><b>EF %{y:.3f}</b><extra></extra>"), row=i, col=1)
        if len(d) >= 6:  # rolling average only once there's enough to average
            fig.add_trace(go.Scatter(
                x=d["session_date_local"], y=d["ef"].rolling(6, min_periods=6).mean(), mode="lines",
                name=f"{t} 6-session avg", showlegend=False, line=dict(width=2, color=color),
                hovertemplate="6-session avg %{y:.3f}<extra></extra>"), row=i, col=1)
        fig.update_yaxes(title_text="W / bpm", row=i, col=1)
    for a in fig.layout.annotations:  # panel titles in primary ink, left-aligned
        a.update(font=dict(color=INK, size=13), x=0, xanchor="left")
    return style(fig, height=260 * len(types) + 40)


def fig_strain_vs_kj(fused: pd.DataFrame) -> go.Figure | None:
    data = fused[fused["strain_per_kj"].notna() & fused["session_type"].isin(TYPE_ORDER)]
    if data.empty:
        return None
    fig = go.Figure()
    for t in TYPE_ORDER:
        d = data[data["session_type"] == t]
        if d.empty:
            continue
        fig.add_trace(go.Scatter(
            x=d["work_kj"], y=d["whoop_strain"], mode="markers", name=f"{t} (n={len(d)})",
            marker=dict(size=9, color=TYPE_COLORS[t], line=dict(width=2, color=SURFACE)),
            customdata=np.stack([d["session_date_local"].astype(str), d["description"], d["whoop_avg_hr"]], axis=-1),
            hovertemplate="%{customdata[0]} · %{customdata[1]}<br>%{x:.0f} kJ of work"
                          "<br>WHOOP strain %{y:.1f} (avg HR %{customdata[2]})<extra></extra>"))
    fig.update_xaxes(title_text="Work done (kJ, from Concept2)", rangemode="tozero")
    fig.update_yaxes(title_text="WHOOP strain (0–21)", range=[0, 21])
    return style(fig)


def fig_pace_vs_hr(fused: pd.DataFrame) -> go.Figure | None:
    """Steady pieces only, so recovery bands are compared at similar intensity."""
    data = fused[(fused["session_type"] == "steady") & fused["ef"].notna() & fused["recovery_band"].notna()]
    if data.empty:
        return None
    fig = go.Figure()
    for band, (color, symbol) in BANDS.items():
        d = data[data["recovery_band"] == band]
        if d.empty:
            continue
        fig.add_trace(go.Scatter(
            x=d["whoop_avg_hr"], y=d["pace_s_per_500m"], mode="markers", name=f"{band} recovery (n={len(d)})",
            marker=dict(size=10, color=color, symbol=symbol, line=dict(width=2, color=SURFACE)),
            customdata=np.stack([d["session_date_local"].astype(str), d["description"], d["pace_s_per_500m"].map(fmt_pace),
                                 d["avg_watts"].round(), d["recovery_pct"]], axis=-1),
            hovertemplate="%{customdata[0]} · %{customdata[1]}<br>%{customdata[2]}/500m (%{customdata[3]} W)"
                          "<br>avg HR %{x} bpm · recovery %{customdata[4]}%<extra></extra>"))
    ticks = np.arange(np.floor(data["pace_s_per_500m"].min() / 5) * 5, data["pace_s_per_500m"].max() + 5, 5)
    fig.update_yaxes(title_text="Pace /500m (faster ↑)", autorange="reversed", tickvals=ticks, ticktext=[fmt_pace(t) for t in ticks])
    fig.update_xaxes(title_text="WHOOP average HR (bpm)")
    return style(fig)


def fig_ef_by_band(fused: pd.DataFrame) -> go.Figure | None:
    """Every steady session as a dot, plus the band mean. No p-values on purpose."""
    data = fused[(fused["session_type"] == "steady") & fused["ef"].notna() & fused["recovery_band"].notna()]
    if data.empty:
        return None
    fig = go.Figure()
    labels = []
    for i, (band, (color, symbol)) in enumerate(BANDS.items()):
        d = data[data["recovery_band"] == band]
        labels.append(f"{band}<br>n={len(d)}" + (" · too few" if 0 < len(d) < 5 else ""))
        if d.empty:
            continue
        jitter = np.linspace(-0.18, 0.18, len(d)) if len(d) > 1 else np.zeros(1)  # spread dots so they don't overlap
        fig.add_trace(go.Scatter(
            x=i + jitter, y=d["ef"], mode="markers", name=band, showlegend=False,
            marker=dict(size=9, color=color, symbol=symbol, line=dict(width=2, color=SURFACE)),
            customdata=np.stack([d["session_date_local"].astype(str), d["description"], d["recovery_pct"]], axis=-1),
            hovertemplate="%{customdata[0]} · %{customdata[1]}<br>recovery %{customdata[2]}%<br>EF %{y:.3f}<extra></extra>"))
        mean = d["ef"].mean()
        fig.add_trace(go.Scatter(
            x=[i - 0.3, i + 0.3], y=[mean, mean], mode="lines", showlegend=False, line=dict(color=INK, width=2),
            hovertemplate=f"{band} mean EF {mean:.3f} (n={len(d)})<extra></extra>"))
    fig.update_xaxes(tickvals=list(range(len(BANDS))), ticktext=labels, range=[-0.6, len(BANDS) - 0.4], showgrid=False)
    fig.update_yaxes(title_text="Steady EF (W / bpm)")
    return style(fig)


def fig_decoupling_summary(sessions: pd.DataFrame) -> go.Figure | None:
    d = sessions[sessions["decoupling_pct"].notna()]
    if d.empty:
        return None
    fig = go.Figure(go.Scatter(
        x=d["session_date_local"], y=d["decoupling_pct"], mode="markers", name="steady piece",
        marker=dict(size=10, color=TYPE_COLORS["steady"], line=dict(width=2, color=SURFACE)),
        customdata=np.stack([d["description"], d["decoupling_minutes"]], axis=-1),
        hovertemplate="%{x|%-d %b %Y} · %{customdata[0]}<br>%{customdata[1]} min analysed"
                      "<br><b>decoupling %{y:.1f}%</b><extra></extra>"))
    fig.add_hline(y=DECOUPLING_THRESHOLD, line=dict(color=INK2, width=1, dash="dot"),
                  annotation=dict(text="5% durability threshold", font=dict(color=INK2), xanchor="left", x=0))
    fig.update_yaxes(title_text="Aerobic decoupling (%)", rangemode="tozero")
    fig.update_layout(showlegend=False)
    return style(fig, height=320)


def fig_decoupling_detail(sessions: pd.DataFrame, strokes: pd.DataFrame, skip_min: float = 5) -> go.Figure | None:
    """Pick a steady piece from the dropdown: rolling watts/HR across the piece, with each half's mean."""
    pieces = sessions[sessions["decoupling_pct"].notna()].sort_values("start_utc", ascending=False)
    if pieces.empty or strokes.empty:
        return None
    fig, buttons = go.Figure(), []
    traces_per_piece = 3
    for k, p in enumerate(pieces.itertuples()):
        s = strokes[strokes["concept2_id"] == p.concept2_id]
        t = s["session_elapsed_s"] / 60
        # Ratio of rolling sums over 20 strokes (~1 min): a smoothed watts-per-bpm line.
        rolling_ef = s["watts"].rolling(20, min_periods=20).sum() / s["c2_hr"].rolling(20, min_periods=20).sum()
        used = t[t >= skip_min]
        start, end = used.min(), used.max()
        mid = start + (end - start) / 2
        visible = k == 0
        fig.add_trace(go.Scatter(x=t, y=rolling_ef, mode="lines", line=dict(color=TYPE_COLORS["steady"], width=2),
                                 name="rolling EF", visible=visible, hovertemplate="%{x:.1f} min · EF %{y:.3f}<extra></extra>"))
        for (a, b, ef, label) in [(start, mid, p.ef_first_half, "1st half"), (mid, end, p.ef_second_half, "2nd half")]:
            fig.add_trace(go.Scatter(x=[a, b], y=[ef, ef], mode="lines", line=dict(color=INK, width=2), name=label,
                                     visible=visible, hovertemplate=f"{label} mean EF {ef:.3f}<extra></extra>"))
        # Scale the y-axis to the analysed part, so the HR-settling spike doesn't flatten the rest.
        analysed = rolling_ef[t >= skip_min].dropna()
        pad = (analysed.max() - analysed.min()) * 0.15
        y_range = [analysed.min() - pad, analysed.max() + pad]
        shapes = [dict(type="rect", xref="x", yref="paper", x0=0, x1=skip_min, y0=0, y1=1,
                       fillcolor=GRID, opacity=0.6, line_width=0, layer="below")]
        title = (f"{fmt_date(p.session_date_local)} · {p.description} · decoupling {p.decoupling_pct:.1f}% "
                 f"({'durable' if p.decoupling_pct < DECOUPLING_THRESHOLD else 'drifting'})")
        vis = [False] * (traces_per_piece * len(pieces))
        vis[k * traces_per_piece:(k + 1) * traces_per_piece] = [True] * traces_per_piece
        buttons.append(dict(label=f"{fmt_date(p.session_date_local)} · {p.description}", method="update",
                            args=[{"visible": vis}, {"shapes": shapes, "title.text": title, "yaxis.range": y_range}]))
        if k == 0:
            fig.update_layout(shapes=shapes, title=dict(text=title, font=dict(color=INK, size=13), x=0.01, y=0.97))
            first_range = y_range
    fig.update_layout(showlegend=False, updatemenus=[dict(
        buttons=buttons, direction="down", x=1, xanchor="right", y=1.18, yanchor="top",
        bgcolor=PAGE, bordercolor=AXIS, font=dict(color=INK, size=11))])
    fig.add_annotation(x=skip_min / 2, y=1, yref="paper", text="HR settling<br>(excluded)", showarrow=False,
                       font=dict(color=INK2, size=10), yanchor="top")
    fig.update_xaxes(title_text="Minutes into session")
    fig.update_yaxes(title_text="Watts per bpm (1-min rolling)")
    fig = style(fig, height=380)
    fig.update_layout(margin=dict(t=80))
    fig.update_yaxes(range=first_range)
    return fig


# ---- session table ---------------------------------------------------------------------
def session_table(sessions: pd.DataFrame, fused: pd.DataFrame) -> str:
    cols = ["concept2_id", "whoop_avg_hr", "whoop_strain", "ef", "recovery_band", "recovery_pct", "hr_attributable"]
    t = sessions.merge(fused[cols], on="concept2_id", how="left").sort_values("start_utc", ascending=False)
    rows = []
    for r in t.itertuples():
        chip = f'<span class="chip" style="--c:{TYPE_COLORS.get(r.session_type, INK2)}">{r.session_type}</span>'
        band = (f'<span class="band" style="--c:{BANDS[r.recovery_band][0]}">{["●", "◆", "▼"][list(BANDS).index(r.recovery_band)]} '
                f'{int(r.recovery_pct)}%</span>') if isinstance(r.recovery_band, str) else "–"
        # WHOOP numbers are shown only when they belong to this piece (see methodology: HR attribution).
        hr_ok = bool(r.matched) and pd.notna(r.hr_attributable) and bool(r.hr_attributable)
        whoop_note = ("not matched to WHOOP" if not r.matched
                      else "" if hr_ok else "shares WHOOP workout: HR not attributable")
        note = "; ".join(x for x in [r.type_note if isinstance(r.type_note, str) else "", whoop_note] if x)
        rows.append(
            f"<tr><td>{fmt_date(r.session_date_local)}</td><td>{chip}</td><td>{html.escape(r.description)}</td>"
            f"<td class=num>{int(r.work_distance_m):,}</td><td class=num>{fmt_pace(r.pace_s_per_500m)}</td>"
            f"<td class=num>{fmt_num(r.avg_watts)}</td><td class=num>{fmt_num(r.stroke_rate_spm)}</td>"
            f"<td class=num>{fmt_num(r.whoop_avg_hr) if hr_ok else '–'}</td>"
            f"<td class=num>{fmt_num(r.ef, '.3f') if hr_ok else '–'}</td>"
            f"<td class=num>{fmt_num(r.whoop_strain, '.1f') if hr_ok else '–'}</td>"
            f"<td class=num>{fmt_num(r.avg_watts * r.work_time_s / 1000)}</td><td>{band}</td>"
            f"<td class=num>{fmt_num(r.decoupling_pct, '.1f') + '%' if pd.notna(r.decoupling_pct) else '–'}</td>"
            f"<td class=note>{html.escape(note)}</td></tr>")
    head = "".join(f"<th>{h}</th>" for h in ["Date", "Type", "Session", "Meters", "Pace /500m", "Watts", "SPM",
                                             "WHOOP HR", "EF", "Strain", "kJ", "Recovery", "Decoupling", "Notes"])
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


# ---- narrative -------------------------------------------------------------------------
def whoop_cant_see(sessions: pd.DataFrame, fused: pd.DataFrame, se: pd.DataFrame) -> list[str]:
    """Plain-English findings that need BOTH data sources. Each states its n."""
    out = []
    summ = same_effort_summary(se)
    if summ:
        out.append(
            f"<b>You haven't plateaued.</b> At the same heart rate, recent steady pieces average {summ['watts']:+.0f} W "
            f"({summ['pct']:+.1f}%) compared with the first half of the block ({summ['n_sessions']} sessions across "
            f"{summ['n_bands']} heart-rate band{'s' if summ['n_bands'] > 1 else ''}; average HR within each band moved "
            f"{summ['hr_gap']:.1f} bpm at most). WHOOP sees the same heart rate. Only the erg "
            f"shows that the same effort now produces more power." + (" <i>Some bands are thin (under 3 sessions in a half).</i>" if summ["thin"] else ""))
    steady = fused[(fused["session_type"] == "steady") & fused["ef"].notna()].sort_values("start_utc")
    if len(steady) >= 2:
        k = 3 if len(steady) >= 6 else 1
        hr0, hr1 = steady["whoop_avg_hr"].head(k).mean(), steady["whoop_avg_hr"].tail(k).mean()
        w0, w1 = steady["avg_watts"].head(k).mean(), steady["avg_watts"].tail(k).mean()
        ef0, ef1 = steady["ef"].head(k).mean(), steady["ef"].tail(k).mean()
        out.append(
            f"<b>More output per heartbeat.</b> In steady pieces, average heart rate went from {hr0:.0f} to {hr1:.0f} bpm, "
            f"while power went from {w0:.0f} to {w1:.0f} W. That's an efficiency change of {100 * (ef1 / ef0 - 1):+.1f}% "
            f"({'first 3 vs latest 3' if k == 3 else 'first vs latest'} of {len(steady)} sessions). WHOOP sees the "
            f"heart rate. Only the erg shows how much power each heartbeat bought."
            + (" <i>Early days: fewer than 6 sessions, so this isn't a trend yet.</i>" if len(steady) < 6 else ""))
    else:
        out.append("<b>Efficiency trend:</b> needs at least 2 steady sessions matched to WHOOP. Not enough data yet.")

    strain = fused[fused["strain_per_kj"].notna() & fused["session_type"].isin(TYPE_ORDER)].reset_index(drop=True)
    best = None
    for i in range(len(strain)):  # most different work at nearly the same strain
        for j in range(i + 1, len(strain)):
            a, b = strain.loc[i], strain.loc[j]
            if abs(a["whoop_strain"] - b["whoop_strain"]) <= 0.5:
                ratio = max(a["work_kj"], b["work_kj"]) / min(a["work_kj"], b["work_kj"])
                if best is None or ratio > best[0]:
                    best = (ratio, a, b)
    if best and best[0] >= 1.3:
        _, a, b = best
        lo, hi = sorted([a, b], key=lambda r: r["work_kj"])
        out.append(
            f"<b>Same strain, very different work.</b> WHOOP scored {fmt_date(lo['session_date_local'])} ({lo['description']}) "
            f"at {lo['whoop_strain']:.1f} and {fmt_date(hi['session_date_local'])} ({hi['description']}) at {hi['whoop_strain']:.1f}. "
            f"But the erg shows {lo['work_kj']:.0f} kJ vs {hi['work_kj']:.0f} kJ, {best[0]:.1f}x the work. Heart-rate strain "
            f"can't tell a hard effort from an efficient one.")

    dec = sessions[sessions["decoupling_pct"].notna()]
    n_steady = int((sessions["session_type"] == "steady").sum())
    if len(dec):
        durable = int((dec["decoupling_pct"] < DECOUPLING_THRESHOLD).sum())
        out.append(
            f"<b>Aerobic durability.</b> In {durable} of {len(dec)} long steady pieces with per-stroke heart rate, HR "
            f"stayed coupled to output (under 5% drift; latest {dec['decoupling_pct'].iloc[-1]:.1f}%). WHOOP's export has no "
            f"heart-rate trace inside a workout, so this only exists because the erg logged HR stroke by stroke. "
            f"That was possible for {len(dec)} of {n_steady} steady pieces.")
    else:
        out.append("<b>Aerobic durability (decoupling):</b> not measurable yet. It needs per-stroke heart rate, i.e. WHOOP "
                   "broadcasting HR to the erg during steady pieces.")

    noted = sessions[sessions["type_note"].notna()]
    if len(noted):
        out.append(f"<b>Context neither device has.</b> {len(noted)} session(s) are tagged by hand "
                   f"(e.g. “{noted['type_note'].iloc[0]}”). To WHOOP and the monitor they look like ordinary rowing.")
    return out


def limitations(sessions: pd.DataFrame, fused: pd.DataFrame) -> list[str]:
    by_type = fused[fused["ef"].notna()].groupby("session_type").size().to_dict()
    n_unmatched = int((~sessions["matched"]).sum())
    return [
        f"<b>Sample size.</b> {len(sessions)} erg sessions, {len(fused)} matched to WHOOP; sessions with usable WHOOP HR by type: "
        f"{', '.join(f'{k} {v}' for k, v in by_type.items()) or 'none yet'}. Everything is descriptive: points, means and "
        f"ranges. No p-values or fitted models, and comparisons with fewer than 5 sessions per group are flagged.",
        "<b>n = 1.</b> One athlete. Nothing here generalises to other rowers. It's a personal trend, not a study.",
        "<b>Heart-rate source.</b> WHOOP's wrist optical HR is the source of truth. Its workout average covers the whole "
        "WHOOP window, including rests and warm-ups. When several erg pieces share one WHOOP workout, WHOOP's HR is "
        "only credited to a piece that makes up 80% or more of the erg time. Per-stroke HR exists only when WHOOP "
        "broadcasts to the erg.",
        f"<b>Auto-detect drift.</b> Erg sessions are matched to WHOOP by time (±15 min). {n_unmatched} session(s) couldn't "
        "be matched and are left out of WHOOP-based metrics rather than guessed. See match_report.csv.",
        "<b>Confounding.</b> Recovery, lifting days and fitness all change together over a training block, so band and "
        "lift comparisons can't separate cause from coincidence.",
    ]


# ---- page ---------------------------------------------------------------------------------
CSS = f"""
:root {{ color-scheme: dark; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: {PAGE}; color: {INK}; font: 15px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width: 1080px; margin: 0 auto; padding: 32px 20px 64px; }}
header h1 {{ font-size: 28px; letter-spacing: -0.01em; margin: 0 0 6px; font-weight: 700; }}
header p {{ color: {INK2}; margin: 0; }}
.eyebrow {{ text-transform: uppercase; letter-spacing: .14em; font-size: 11px; color: {INK2}; font-weight: 600; }}
.banner {{ border: 1px solid #fbb31555; background: #fbb3150f; color: {INK}; border-radius: 12px; padding: 10px 14px; margin: 18px 0 0; font-size: 13px; }}
.tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 24px 0 8px; }}
.tile, .card {{ background: {SURFACE}; border: 1px solid rgba(255,255,255,.08); border-radius: 16px; }}
.tile {{ padding: 16px 18px; }}
.tile-label {{ text-transform: uppercase; letter-spacing: .12em; font-size: 11px; color: {INK2}; font-weight: 600; }}
.tile-value {{ font-size: 32px; font-weight: 700; margin: 6px 0 2px; }}
.tile-sub {{ color: {INK2}; font-size: 12.5px; }}
section {{ margin-top: 28px; }}
section h2 {{ font-size: 18px; margin: 0 0 4px; }}
section > p.sub {{ color: {INK2}; margin: 0 0 12px; font-size: 14px; }}
.card {{ padding: 8px; overflow: hidden; }}
.grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
@media (max-width: 760px) {{ .grid2 {{ grid-template-columns: 1fr; }} .tile-value {{ font-size: 26px; }}
    .explain-body {{ padding: 0 12px 6px 14px; }} .explain-body ul {{ padding-left: 18px; }} }}
.empty {{ color: {INK2}; padding: 40px 16px; text-align: center; font-size: 14px; }}
.legend-row {{ display: flex; flex-wrap: wrap; gap: 14px; color: {INK2}; font-size: 13px; margin: 0 0 10px; }}
.chip {{ display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: {INK}; }}
.chip::before {{ content: ""; width: 10px; height: 10px; border-radius: 3px; background: var(--c); }}
.band {{ color: var(--c); white-space: nowrap; }}
.callout {{ background: linear-gradient(180deg, #1b2230, {SURFACE}); border: 1px solid #338ced44; border-radius: 16px; padding: 6px 22px; }}
.callout li, .limits li {{ margin: 12px 0; }}
.callout b {{ color: {INK}; }}
.limits {{ color: {INK2}; }} .limits b {{ color: {INK}; }}
.table-wrap {{ overflow-x: auto; border-radius: 16px; border: 1px solid rgba(255,255,255,.08); background: {SURFACE}; max-height: 560px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th {{ position: sticky; top: 0; background: {SURFACE}; color: {INK2}; text-align: left; font-weight: 600; font-size: 11px;
      text-transform: uppercase; letter-spacing: .08em; padding: 10px; border-bottom: 1px solid {AXIS}; white-space: nowrap; }}
td {{ padding: 8px 10px; border-bottom: 1px solid {GRID}; white-space: nowrap; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
td.note {{ color: {INK2}; white-space: normal; min-width: 180px; }}
details.explain {{ margin: 0 0 12px; border: 1px solid rgba(255,255,255,.08); border-radius: 12px; background: {SURFACE}; }}
details.explain summary {{ cursor: pointer; list-style: none; padding: 10px 14px; font-size: 13px; font-weight: 600; color: {INK};
    display: flex; align-items: center; gap: 8px; }}
details.explain summary::-webkit-details-marker {{ display: none; }}
details.explain summary::before {{ content: "›"; display: inline-block; font-size: 18px; line-height: 1; color: #338ced;
    transition: transform .15s; }}
details.explain[open] summary::before {{ transform: rotate(90deg); }}
details.explain summary:focus-visible {{ outline: 2px solid #338ced; outline-offset: 2px; border-radius: 12px; }}
.explain-body {{ padding: 0 18px 8px 34px; color: {INK2}; font-size: 14px; }}
.explain-body b {{ color: {INK}; }} .explain-body li {{ margin: 6px 0; }} .explain-body p {{ margin: 0 0 6px; }}
.pitch {{ background: linear-gradient(180deg, #1b2230, {SURFACE}); border: 1px solid #338ced44; border-radius: 16px; padding: 22px 24px; }}
.pitch .lead {{ font-size: 16px; color: {INK}; margin: 0 0 18px; line-height: 1.55; }}
.pitch .cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; }}
.pitch h3 {{ font-size: 11px; text-transform: uppercase; letter-spacing: .12em; color: #338ced; margin: 0 0 6px; }}
.pitch .cols p {{ color: {INK2}; font-size: 14px; margin: 0; line-height: 1.55; }}
.pitch .cols b, .pitch .sign b {{ color: {INK}; }}
.pitch .sign {{ border-top: 1px solid {GRID}; margin: 18px 0 0; padding-top: 14px; color: {INK2}; font-size: 14.5px; line-height: 1.55; }}
html {{ scroll-behavior: smooth; }} section[id] {{ scroll-margin-top: 16px; }}
.starter {{ margin: 22px 0 0; background: {SURFACE}; border: 1px solid rgba(255,255,255,.08); border-left: 3px solid #338ced;
    border-radius: 16px; padding: 18px 22px; }}
.starter .eyebrow {{ color: #338ced; }}
.starter h2 {{ font-size: 20px; margin: 4px 0 6px; }}
.starter > p {{ color: {INK2}; margin: 0 0 14px; font-size: 14.5px; }}
.starter ol {{ margin: 0; padding: 0; list-style: none; display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; counter-reset: step; }}
.starter li {{ counter-increment: step; background: {PAGE}; border: 1px solid {GRID}; border-radius: 12px; padding: 12px 14px 12px 48px;
    position: relative; font-size: 14px; color: {INK2}; }}
.starter li::before {{ content: counter(step); position: absolute; left: 14px; top: 12px; width: 22px; height: 22px; border-radius: 50%;
    background: #338ced; color: {PAGE}; font-weight: 700; font-size: 12.5px; display: grid; place-items: center; }}
.starter li b, .starter > p b {{ color: {INK}; }}
.starter .path {{ margin: 14px 0 0; font-size: 14px; color: {INK2}; }}
.starter .path a {{ color: {INK}; text-decoration: none; border-bottom: 1px solid #338ced; white-space: nowrap; }}
.starter .path a:hover, .starter .path a:focus-visible {{ color: #338ced; }}
.pitch-sec {{ margin-top: 30px; }}
.pitch-sec .eyebrow {{ color: #338ced; }}
.pitch-sec h2 {{ font-size: 34px; line-height: 1.15; letter-spacing: -0.015em; margin: 6px 0 16px; font-weight: 800; }}
.pitch-sec h2::after {{ content: ""; display: block; width: 72px; height: 4px; border-radius: 2px; margin-top: 12px;
    background: linear-gradient(90deg, #338ced, #00a888); }}
.pitch {{ border-color: #338ced88; box-shadow: 0 0 0 1px #338ced22, 0 12px 40px -12px #338ced55; }}
@media (max-width: 760px) {{ .pitch-sec h2 {{ font-size: 27px; }} .starter {{ padding: 16px; }} }}
.views {{ display: inline-flex; gap: 4px; padding: 4px; margin: 0 0 22px; background: {SURFACE};
    border: 1px solid rgba(255,255,255,.08); border-radius: 999px; }}
.views a {{ padding: 8px 16px; border-radius: 999px; color: {INK2}; text-decoration: none; font-size: 13.5px; font-weight: 600; }}
.views a:hover {{ color: {INK}; }}
.views a[aria-current="page"] {{ background: #338ced; color: {PAGE}; }}
.views a:focus-visible {{ outline: 2px solid #338ced; outline-offset: 2px; }}
.banner.real {{ border-color: #338ced55; background: #338ced0f; }}
.conclusion-sec {{ margin-top: 48px; }}
.conclusion-sec .eyebrow {{ color: #00a888; }}
.conclusion-sec h2 {{ font-size: 26px; margin: 4px 0 12px; font-weight: 800; letter-spacing: -0.01em; }}
.conclusion {{ background: {SURFACE}; border: 1px solid rgba(255,255,255,.08); border-left: 3px solid #00a888;
    border-radius: 16px; padding: 20px 24px; }}
.conclusion .lead {{ font-size: 17px; color: {INK}; margin: 0 0 16px; line-height: 1.5; }}
.conclusion ol {{ margin: 0; padding-left: 20px; color: {INK2}; font-size: 14.5px; }}
.conclusion li {{ margin: 0 0 10px; line-height: 1.55; }} .conclusion li::marker {{ color: #00a888; font-weight: 700; }}
.conclusion b {{ color: {INK}; }}
.conclusion .next {{ border-top: 1px solid {GRID}; margin: 14px 0 0; padding-top: 12px; color: {INK2}; font-size: 14px; }}
.conclusion a {{ color: {INK}; border-bottom: 1px solid #00a888; text-decoration: none; }}
footer {{ margin-top: 40px; color: {INK2}; font-size: 12px; border-top: 1px solid {GRID}; padding-top: 16px; }}
"""


# ---- "What am I looking at?" dropdowns ----------------------------------------------
# One plain-English explainer per section: what is plotted, how to read it,
# what "good" looks like, and what to be careful about.
EXPLAINERS = {
    "kpis": """
<p><b>The headline numbers for the whole period.</b></p>
<ul>
<li><b>Sessions analyzed</b>: erg sessions from your Concept2 log, after removing duplicates and junk rows (like the
monitor left running). "Matched to WHOOP" is how many could be linked to a WHOOP workout by time.</li>
<li><b>Total meters</b>: meters rowed during work. Paddling between intervals isn't counted.</li>
<li><b>Steady efficiency</b>: power per heartbeat on steady pieces (watts ÷ heart rate). The big number is the average of
your latest 3 steady sessions; the small line compares it with your first 3. <b>Higher is better</b>: more power for the
same heart rate means your aerobic fitness is improving.</li>
<li><b>Same effort, more output</b>: the plateau test. Steady sessions are grouped by heart rate, and the number is how
many more watts the recent ones produce than earlier ones <i>at the same heart rate</i>. It's usually smaller than the
efficiency change, because it holds effort fixed instead of letting it creep up. That makes it the more conservative
claim, and the one to trust.</li>
<li><b>Best 500m / Best 2k</b>: your fastest flat-out test at that distance, with its pace per 500m and the date.
"No test logged yet" just means there isn't one in the data.</li>
</ul>""",

    "cant_see": """
<p><b>Findings that need both devices.</b> Each one is written automatically from the data, and appears only when there's
enough data to say it.</p>
<ul>
<li>WHOOP only knows what your body went through (heart rate, strain). Concept2 only knows what you produced (watts,
meters). Each point here combines the two.</li>
<li>Every finding says how many sessions it's based on. A finding from 3 sessions is a hint, not a conclusion.</li>
</ul>""",

    "same_effort": """
<p><b>The plateau test.</b> Strain and recovery can look the same week after week, and that feels like a plateau. This
chart checks whether the <b>same effort</b> is quietly producing <b>more power</b>.</p>
<ul>
<li><b>Effort</b> here is WHOOP's average heart rate for the piece. Sessions are grouped into 5-bpm bands (e.g. 140–144),
so everything in one panel took roughly the same effort. Each panel title shows the average HR earlier vs recently, so
you can check the effort really was the same.</li>
<li><b>Each dot</b> is one steady session: up the side is its average watts from the erg. <b>Grey</b> dots are the first
half of the training block, <b>blue</b> dots the second half.</li>
<li><b>The two flat lines</b> are the average watts in each half (dotted grey = earlier, solid blue = recent). The label
is the gap. <b>A blue line above the grey one means you're fitter</b>: same heartbeat, more watts.</li>
<li><b>Why this matters:</b> you could work this out yourself by digging through two apps. This puts it in one picture.</li>
<li><b>Careful:</b> heart rate stands in for how hard it felt, which isn't perfect (heat, caffeine and sleep move HR too).
Steady pieces only, because interval averages include the rests. A band only shows up with 2+ sessions in each half;
fewer than 3 is flagged "thin data". Averages only, no p-values.</li>
</ul>""",

    "ef": """
<p><b>What's plotted:</b> each dot is one session. Up the side is <b>watts per heartbeat</b> (Concept2 average watts ÷ WHOOP
average heart rate); along the bottom is the date. For example, 150 W at 140 bpm = 1.07.</p>
<ul>
<li><b>One panel per session type</b>, because they can't be compared: a steady piece at 145 bpm and intervals at 165 bpm
give very different numbers.</li>
<li><b>The line</b> is the average of the last 6 sessions of that type. It only appears once there are 6, so it isn't
drawn through noise.</li>
<li><b>How to read it:</b> a line going <b>up</b> means you're producing more power for the same heart rate. That's
aerobic fitness improving. Flat means holding steady.</li>
<li><b>Careful:</b> single dots jump around with sleep, heat, caffeine, stress or a bad HR reading. Trust the line more
than any one dot. Hover over a dot to see that session's watts and heart rate.</li>
</ul>""",

    "strain": """
<p><b>What's plotted:</b> each dot is one session. Along the bottom is the <b>actual work you did</b> in kilojoules, measured
by the erg (watts × time). Up the side is the <b>WHOOP strain</b> it gave you. Colour = session type.</p>
<ul>
<li><b>How to read it:</b> dots further <b>right</b> at the same height did more work for the same strain.</li>
<li><b>Why it curves:</b> WHOOP strain gets harder to climb the higher it goes (going from 18 to 19 takes far more than
going from 4 to 5), so doubling your work doesn't double your strain. That's why the cloud flattens out at the top.</li>
<li><b>Intervals sit higher</b> than steady pieces for the same work, because hard efforts push heart rate up, and strain is
built from heart rate.</li>
<li><b>What WHOOP can't tell you:</b> two sessions with the same strain can contain very different amounts of work. As you
get fitter, sessions of the same type should drift right or down: same work, less strain.</li>
</ul>""",

    "recovery": """
<p><b>Does that morning's WHOOP recovery change how well you row?</b> Steady pieces only, so the effort level is comparable.</p>
<ul>
<li><b>Left chart:</b> each shape is one steady session. Along the bottom is average heart rate; up the side is pace,
with <b>faster at the top</b>. Shape and colour show the recovery band that morning: ● green (67%+), ◆ yellow (34–66%),
▼ red (33% or less).</li>
<li><b>How to read the left chart:</b> a shape higher up at the same heart rate rowed faster for the same effort. If green
shapes sit above yellow and red, you row better on recovered days.</li>
<li><b>Right chart:</b> the same sessions' efficiency (watts per heartbeat), grouped by band. The white bar is the band's
average; "n" is how many sessions are in it, and bands with fewer than 5 are marked "too few".</li>
<li><b>Careful:</b> there's no statistical test here on purpose. Low-recovery days tend to cluster in hard training
weeks, so a gap between bands could be coincidence. Treat it as a pattern to watch, not proof.</li>
</ul>""",

    "decoupling": """
<p><b>Does your heart rate creep up during a long steady piece even though your power stays the same?</b> That creep is
called cardiac drift. Less of it means a stronger aerobic base.</p>
<ul>
<li><b>Top chart:</b> each dot is one steady piece. Up the side is how much your watts-per-heartbeat dropped from the first
half to the second half. <b>Below the 5% line = durable</b>; lower is better, and dots trending down over the weeks
means your endurance is improving.</li>
<li><b>Bottom chart:</b> pick a session from the dropdown. The blue line is watts per heartbeat, smoothed over about a
minute, from start to finish. The grey zone is the first 5 minutes, which are left out because heart rate is still rising
to its working level. The two white bars are the averages for each half. If the second bar is lower, heart rate drifted
up: usually fatigue, heat or dehydration.</li>
<li><b>Why only some sessions:</b> this needs a heart-rate reading on every stroke, which only exists when your WHOOP
broadcasts heart rate to the erg. WHOOP's own export has no heart-rate trace inside a workout. It also needs at least
20 minutes of steady rowing.</li>
</ul>""",

    "table": """
<p><b>Every session, newest first.</b> A dash (–) means the number isn't available or isn't trustworthy for that session.</p>
<ul>
<li><b>Type</b>: steady, intervals, test or other (warm-ups, arms-only, odd pieces). Set by rules from the workout's
structure and stroke rate, and fixable by hand.</li>
<li><b>Pace /500m, Watts, SPM</b>: from the erg. SPM = strokes per minute.</li>
<li><b>WHOOP HR, Strain</b>: from the matching WHOOP workout. Blank if the session couldn't be matched, or if that WHOOP
workout also contained another erg piece (WHOOP's average would be a blend of both).</li>
<li><b>EF</b>: efficiency factor = watts ÷ WHOOP heart rate. Only compare it within the same type.</li>
<li><b>kJ</b>: total work done (watts × time ÷ 1000).</li>
<li><b>Recovery</b>: that morning's WHOOP recovery score and band (● green, ◆ yellow, ▼ red).</li>
<li><b>Decoupling</b>: heart-rate drift through the piece (steady pieces with per-stroke heart rate only).</li>
<li><b>Notes</b>: why a column is blank, or a hand-written tag like "arms only".</li>
</ul>""",

    "limits": """
<p><b>How much to trust all of the above.</b> This is one person's data, with a modest number of sessions, so the report
describes patterns rather than proving causes.</p>
<ul>
<li>No statistical tests or prediction models are used: with this much data they'd mostly find noise.</li>
<li>Small groups are flagged ("too few", "early days") instead of hidden, so you can see where the evidence is thin.</li>
<li>When something can't be measured honestly (no heart rate, no match), the report says so instead of estimating it.</li>
</ul>""",
}


def explainer(key: str) -> str:
    """A collapsible 'What am I looking at?' panel (native <details>, so it works without JS and with a keyboard)."""
    return (f'<details class="explain"><summary>What am I looking at?</summary>'
            f'<div class="explain-body">{EXPLAINERS[key]}</div></details>')


# ---- Starter ---------------------------------------------------------------------------
# A "start here" card under the header: what the page is, how to use it, and a
# short path through it for someone with two minutes.
STARTER = """<section class="starter" aria-labelledby="start-here"><div class="eyebrow">Start here</div>
<h2 id="start-here">New to this report? Here's how to read it</h2>
<p>WHOOP tells you how hard a session was on your body. The erg tells you how much work you did. Put together, they answer
the question every rower asks in a flat stretch of training: <b>have I plateaued, or is the same effort quietly
producing more power?</b></p>
<ol>
<li><b>Start with the tiles.</b> The row of numbers just below is the headline: how many sessions, total meters,
efficiency and best times.</li>
<li><b>Open the dropdowns.</b> Every section has a <b>"What am I looking at?"</b> button. Click it for a plain-English
explanation of the chart and what good looks like.</li>
<li><b>Hover the charts.</b> Point at any dot or line to see the exact numbers. Click a name in a chart's legend to hide
or show it.</li>
</ol>
<p class="path">Only got two minutes? Read <a href="#cant-see">What WHOOP can't see</a> → <a href="#same_effort">Same effort, more
output</a> → <a href="#conclusion">Conclusion</a>.</p>
</section>"""


# ---- The pitch -------------------------------------------------------------------------
# "Why this project, and why me": the first thing a reader sees, right under the title.
# Static text on purpose: it describes the project, not the numbers, so it reads the
# same on the demo data and the real data.
PITCH = """<section id="why-me" class="pitch-sec"><div class="eyebrow">Why this exists</div>
<h2>Why this project, and why me</h2><div class="pitch">
<p class="lead">I row lightweight for UCF and wear a WHOOP every day. Every rower hits weeks where strain and recovery look
the same day after day, and it feels like a plateau. My idea: <b>show that rower the deeper
story.</b> If the same effort is quietly producing more power, they're not stuck, they just can't see it yet. This
project finds that proof automatically and puts it in one picture.</p>
<div class="cols">
<div><h3>The gap</h3><p>WHOOP measures the <b>cost</b> of a session: heart rate, strain, recovery. The erg measures the
<b>output</b>: watts, pace, work. Strain alone can't tell "stuck" from "same effort, more watts". You
<i>could</i> line the two apps up by hand. Nobody does, so the progress stays invisible.</p></div>
<div><h3>What I built</h3><p>A full pipeline, end to end. It parses messy real exports, matches workouts across time zones and
daylight saving, then runs the metrics as SQL in DuckDB, checks them with tests and charts them in this report. It ends in a
product spec for <b>"Erg Mode"</b>, led by a <b>same effort, more output</b> card, with an A/B test design and sample
sizes, because analysis only matters if it changes the product.</p></div>
<div><h3>How I work</h3><p>I'd rather say "not enough data" than show a pretty number I can't defend. No p-values on a
handful of sessions, every metric states its own limits, and every number traces back to a SQL file and a test. With
health data, being careful is what earns members' trust.</p></div>
</div>
<p class="sign">What I'd bring to WHOOP: <b>I'm the member and the analyst.</b> I know what the last 500 of a 2k feels
like, and I know how to check whether the data agrees. Give me real member questions and I'll treat the answers with the
same care.</p>
</div></section>"""


# ---- Conclusion ---------------------------------------------------------------------------
SPEC_URL = "https://github.com/emilianofernandez1886/whoop-erg-fusion/blob/main/docs/feature_spec.md"


def conclusion(sessions: pd.DataFrame, fused: pd.DataFrame, se: pd.DataFrame) -> str:
    """The bottom line, written from the numbers so it always matches the charts above.

    Each point only appears when the data behind it exists; otherwise the lead says what's missing.
    """
    summ = same_effort_summary(se)
    steady = fused[(fused["session_type"] == "steady") & fused["ef"].notna()].sort_values("start_utc")
    dec = sessions[sessions["decoupling_pct"].notna()]

    if summ:
        lead = (f"<b>The same effort is producing more power.</b> At matched heart rate, recent steady pieces hold "
                f"{summ['watts']:+.0f} W ({summ['pct']:+.1f}%) more than earlier in the block. That's progress strain "
                f"and recovery alone can't show.")
    else:
        lead = ("<b>Not enough matched data for a conclusion yet.</b> The comparison needs steady sessions at similar "
                "heart rates in both the earlier and recent part of the block. Until then, this page doesn't claim one.")

    points = []
    if summ:
        points.append(f"<b>The plateau wasn't real.</b> {summ['n_sessions']} steady sessions across {summ['n_bands']} "
                      f"heart-rate band{'s' if summ['n_bands'] > 1 else ''}, with effort matched to within "
                      f"{summ['hr_gap']:.1f} bpm. The gain is fitness, not trying harder.")
    if len(steady) >= 6:
        ef0, ef1 = steady["ef"].head(3).mean(), steady["ef"].tail(3).mean()
        points.append(f"<b>Efficiency agrees.</b> Watts per heartbeat on steady pieces moved {100 * (ef1 / ef0 - 1):+.1f}% "
                      f"(first 3 vs latest 3 of {len(steady)}). Two different measures, same direction.")
    if len(dec):
        durable = int((dec["decoupling_pct"] < DECOUPLING_THRESHOLD).sum())
        points.append(f"<b>Durability holds.</b> {durable} of {len(dec)} long steady pieces kept heart rate coupled to "
                      f"output (under 5% drift), so the extra power isn't fading late in the piece.")
    points.append("<b>Neither app shows this on its own.</b> WHOOP sees the heart rate, the erg sees the watts. The "
                  "insight only exists once they're joined session by session, which is what Erg Mode would do "
                  "automatically for every rower.")
    items = "".join(f"<li>{x}</li>" for x in points)
    demo = (" These numbers come from the synthetic demo; the <b>My real data</b> tab will show mine once my WHOOP "
            "export is in.") if IS_SAMPLE else ""
    return f"""<section id="conclusion" class="conclusion-sec"><div class="eyebrow">Bottom line</div>
<h2>Conclusion</h2><div class="conclusion">
<p class="lead">{lead}</p>
<ol>{items}</ol>
<p class="next"><b>What's next:</b> run it on my real WHOOP data, then test it properly. The
<a href="{SPEC_URL}">Erg Mode spec</a> sets out how: an A/B test on 8-week retention, with the sample size it would
need.{demo}</p>
</div></section>"""


def view_tabs() -> str:
    """Pill switch between the synthetic demo and my real data (two sibling HTML files)."""
    tab = lambda href, label, here: f'<a href="{href}"' + (' aria-current="page"' if here else "") + f">{label}</a>"
    return (f'<nav class="views" aria-label="Choose data">{tab(SAMPLE_FILE, "Synthetic demo", IS_SAMPLE)}'
            f'{tab(REAL_FILE, "My real data", not IS_SAMPLE)}</nav>')


def awaiting_page() -> str:
    """Placeholder for the real-data tab until the WHOOP export is added.

    Without WHOOP nothing gets fused, so a half-empty report would undersell the
    project. This page just says what it's waiting for; `make all` replaces it
    with the full report as soon as the export is in data/raw/whoop.
    """
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>WHOOP × Concept2 Erg Fusion</title><style>{CSS}
.awaiting {{ min-height: 60vh; display: grid; place-content: center; text-align: center; gap: 10px; }}
.awaiting h1 {{ font-size: 30px; font-weight: 700; color: #5c6066; margin: 0; letter-spacing: -0.01em; }}
.awaiting p {{ color: #5c6066; margin: 0; font-size: 14.5px; }}
.awaiting a {{ color: {INK2}; }}
</style></head>
<body><main>
{view_tabs()}
<section class="awaiting" aria-live="polite">
<h1>Awaiting WHOOP Data Export</h1>
<p>My real erg + WHOOP report will appear here once my export comes through.</p>
<p>In the meantime, the <a href="{SAMPLE_FILE}">synthetic demo</a> runs the exact same pipeline.</p>
</section>
<footer>Independent portfolio project; not affiliated with or endorsed by WHOOP or Concept2.</footer>
</main></body></html>"""


def build_html(data: dict[str, pd.DataFrame]) -> str:
    s, f, st, se = data["sessions"], data["fused"], data["strokes"], data["same_effort"]
    no_whoop = f"Not enough data yet: needs erg sessions matched to WHOOP workouts ({len(f)} so far)."
    span = f"{fmt_date(s['session_date_local'].min())} – {fmt_date(s['session_date_local'].max())}" if len(s) else ""
    banner = ('<div class="banner"><b>Demo data.</b> These charts use synthetic sessions modelled on a collegiate '
              'lightweight rower\'s training (generated by <code>synth.py</code>) while my WHOOP data export is on its '
              'way. The pipeline, SQL and method are the same ones that will run on my own UCF erg and WHOOP data in the '
              '<b>My real data</b> tab.</div>') if IS_SAMPLE else ""
    if not IS_SAMPLE:
        n_matched = int(s["matched"].sum()) if len(s) else 0
        status = (f"{n_matched} of {len(s)} matched to WHOOP." if n_matched else
                  "No sessions matched to WHOOP yet, so the WHOOP-based charts are waiting on that data.")
        banner = (f'<div class="banner real"><b>My real data.</b> {len(s)} of my own Concept2 sessions ({html.escape(span)}). '
                  f'{status} Same pipeline and method as the demo.</div>')
    tabs = view_tabs()
    sections = [
        ("same_effort", "Same effort, more output", "The plateau test. Steady pieces grouped by heart rate, so each panel is "
         "the same effort. If the recent (blue) average sits above the earlier (grey) one, the same heartbeat now buys more watts.",
         to_div(fig_same_effort(f, se), "Not enough data yet: needs steady sessions at similar heart rates in both the earlier "
                "and recent half of the block (2+ in each).")),
        ("ef", "Efficiency over time", "Watts per heartbeat (Concept2 watts ÷ WHOOP average HR). Only compared within a session "
         "type; the line is a 6-session rolling average once a type has 6+ sessions.",
         to_div(fig_ef_trend(f), no_whoop)),
        ("strain", "Strain vs. work done", "WHOOP strain against the actual mechanical work. Strain is a saturating 0–21 scale, so "
         "the cloud flattens as work grows. Read it as a curve, not a single ratio.",
         to_div(fig_strain_vs_kj(f), no_whoop)),
    ]
    recovery = (f'<section><h2>Recovery context</h2><p class="sub">Steady pieces only, so intensity is comparable. Left: pace '
                f'against heart rate (faster is up). Right: every session\'s efficiency by that morning\'s recovery, with the '
                f'band mean. Descriptive only, no p-values.</p>{explainer("recovery")}<div class="grid2">'
                f'<div class="card">{to_div(fig_pace_vs_hr(f), no_whoop)}</div>'
                f'<div class="card">{to_div(fig_ef_by_band(f), no_whoop)}</div></div></section>')
    no_dec = "Not measurable yet: decoupling needs per-stroke heart rate (WHOOP broadcasting HR to the erg) on steady pieces of 20+ minutes."
    decoupling = (f'<section><h2>Aerobic decoupling</h2><p class="sub">Does heart rate drift up while output holds steady? '
                  f'Under 5% = durable. Top: every measurable steady piece. Bottom: pick a piece to see the first-half vs. '
                  f'second-half efficiency.</p>{explainer("decoupling")}<div class="card">{to_div(fig_decoupling_summary(s), no_dec)}</div>'
                  f'<div class="card" style="margin-top:12px">{to_div(fig_decoupling_detail(s, st), no_dec)}</div></section>')
    body = "".join(f'<section id="{k}"><h2>{h}</h2><p class="sub">{p}</p>{explainer(k)}<div class="card">{c}</div></section>'
                   for k, h, p, c in sections)
    callout = "".join(f"<li>{x}</li>" for x in whoop_cant_see(s, f, se))
    limits = "".join(f"<li>{x}</li>" for x in limitations(s, f))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>WHOOP × Concept2 Erg Fusion</title><style>{CSS}</style><script>{get_plotlyjs()}</script></head>
<body><main>
{tabs}
<header><div class="eyebrow">Erg fusion report · {html.escape(span)}</div>
<h1>What the erg knows that WHOOP doesn't</h1>
<p>Concept2 output (watts, pace, work) joined to WHOOP physiology (heart rate, strain, recovery, sleep).</p>{banner}</header>
{PITCH}
{STARTER}
<div class="tiles">{kpi_tiles(s, f, se)}</div>{explainer("kpis")}
<section id="cant-see"><h2>What WHOOP can't see</h2>{explainer("cant_see")}<div class="callout"><ul>{callout}</ul></div></section>
{body}{recovery}{decoupling}
<section><h2>Every session</h2><p class="sub">Newest first. WHOOP columns are blank when the session wasn't matched, or when
its WHOOP workout also contained another erg piece.</p>{explainer("table")}{session_table(s, f)}</section>
{conclusion(s, f, se)}
<section><h2>Limitations</h2>{explainer("limits")}<ul class="limits">{limits}</ul></section>
<footer>Built {date.today():%-d %b %Y} with Python, DuckDB and Plotly. Independent portfolio project; not affiliated with or
endorsed by WHOOP or Concept2. Method: docs/methodology.md.</footer>
</main></body></html>"""


def main() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    data = load(con)
    con.close()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not IS_SAMPLE and data["n_whoop"] == 0:
        OUT_PATH.write_text(awaiting_page(), encoding="utf-8")
        print(f"report: {OUT_PATH} (placeholder: awaiting WHOOP data export)")
        return
    OUT_PATH.write_text(build_html(data), encoding="utf-8")
    print(f"report: {OUT_PATH} ({OUT_PATH.stat().st_size / 1e6:.1f} MB, "
          f"{len(data['sessions'])} sessions, {len(data['fused'])} matched)")


if __name__ == "__main__":
    main()
