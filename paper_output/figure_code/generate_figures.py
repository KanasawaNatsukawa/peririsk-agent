"""Regenerate the PeriRisk report figures with the Nature Figure Craft style system.

Run with the project's Python (matplotlib, numpy and pandas installed):
    python paper_output/figure_code/generate_figures.py

The five schematics/data panels are drawn at an exact 180 mm double-column
width.  The Word report embeds a 146 mm PNG preview; PDF and SVG vector masters
are written alongside it without tight-bbox width drift.
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import FancyArrowPatch, Rectangle


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE.parent / "figures"
SKILL_ASSETS = Path.home() / ".agents" / "skills" / "nature-figure-production" / "assets"
sys.path.insert(0, str(SKILL_ASSETS))

import nature_style as ns  # noqa: E402


ns.set_outdir(OUT)

# Semantic palette used consistently across all five figures.
INK = "#1F2933"
SECONDARY = "#4B5563"
FLOW = "#6B7280"
RULE = "#C5CBD1"
PAPER = "#FFFFFF"
MODEL = "#2F6F9F"
MODEL_FILL = "#EDF4F8"
LOCAL = "#0F7C78"
LOCAL_FILL = "#ECF5F4"
WARM = "#B65A3A"
WARM_FILL = "#FBF0EA"


def arrow(ax, x1, y1, x2, y2, color=FLOW, lw=0.8, style="-|>", rad=0.0, ls="-"):
    patch = FancyArrowPatch(
        (x1, y1), (x2, y2), arrowstyle=style, mutation_scale=7,
        lw=lw, color=color, linestyle=ls, shrinkA=0, shrinkB=0,
        connectionstyle=f"arc3,rad={rad}", zorder=4,
    )
    ax.add_patch(patch)


def node(ax, x, y, w, h, title, sub=None, edge=FLOW, face=PAPER, title_color=INK,
         sub_color=SECONDARY, strong=False, lw=0.8):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=face, edgecolor=edge,
                           linewidth=lw, joinstyle="miter", zorder=2))
    if sub is None:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center",
                color=title_color, fontsize=8.4,
                fontweight="bold" if strong else "normal", linespacing=1.25, zorder=5)
    else:
        ax.text(x + w / 2, y + h * 0.64, title, ha="center", va="center",
                color=title_color, fontsize=8.2,
                fontweight="bold" if strong else "normal", linespacing=1.2, zorder=5)
        ax.text(x + w / 2, y + h * 0.30, sub, ha="center", va="center",
                color=sub_color, fontsize=7.2, linespacing=1.25, zorder=5)


def schematic(width_mm=180, height_mm=90, preset="readable"):
    fig, spec = ns.new_figure("double", height_mm=height_mm, preset=preset,
                              constrained=False)
    if width_mm != 180:
        # All report figures use the official 180 mm double-column canvas.
        raise ValueError("schematic width is fixed at 180 mm")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 180)
    ax.set_ylim(0, height_mm)
    ax.axis("off")
    return fig, spec, ax


def fig1():
    """Three task modes: local prerequisites, model choice points, and stops."""
    fig, spec, ax = schematic(height_mm=88)

    rows = [(58.0, "Quick HR\ncheck"), (32.0, "Full pre-op\nassessment"), (6.0, "Discrepancy\nreview")]
    for y, label in rows:
        ax.text(4, y + 8.5, label, ha="left", va="center", color=INK,
                fontsize=8.5, fontweight="bold", linespacing=1.2)
    ax.plot([40, 40], [3, 85], color=RULE, lw=0.6)

    # Quick HR check.
    y, h = 58.0, 17.0
    node(ax, 44, y, 23, h, "Record")
    node(ax, 72, y, 25, h, "Quality gate", "pass or stop")
    node(ax, 102, y, 27, h, "PPG HR")
    for x1, x2 in [(67, 72), (97, 102)]:
        arrow(ax, x1, y + h / 2, x2, y + h / 2)
    ax.text(134, y + h / 2, "No ASA\nNo full report", ha="left", va="center",
            color=SECONDARY, fontsize=7.5, linespacing=1.3)

    # Full assessment.
    y = 32.0
    node(ax, 44, y, 21, h, "Record")
    node(ax, 70, y, 29, h, "Ledger + quality", "16-item pre-op ledger")
    node(ax, 104, y, 31, h, "PPG HR / ASA rule", "model selects order",
         edge=MODEL, face=MODEL_FILL, title_color=MODEL, strong=True)
    node(ax, 140, y, 32, h, "Window review", "only if |ΔHR| > 3",
         edge=WARM, face=WARM_FILL, title_color=WARM)
    for x1, x2 in [(65, 70), (99, 104)]:
        arrow(ax, x1, y + h / 2, x2, y + h / 2)
    arrow(ax, 135, y + h / 2, 140, y + h / 2, color=WARM, ls=(0, (3, 2)))

    # Discrepancy review.
    y = 6.0
    node(ax, 44, y, 23, h, "Record")
    node(ax, 72, y, 25, h, "Quality gate", "pass or stop")
    node(ax, 102, y, 42, h, "PPG HR + window review", "model selects order\nboth required",
         edge=MODEL, face=MODEL_FILL, title_color=MODEL, strong=True)
    for x1, x2 in [(67, 72), (97, 102)]:
        arrow(ax, x1, y + h / 2, x2, y + h / 2)
    ax.text(148, y + h / 2, "No ASA\nNo full report", ha="left", va="center",
            color=SECONDARY, fontsize=7.5, linespacing=1.3)

    ns.save_all("fig1_modes", fig, spec=spec)
    plt.close(fig)


def fig2():
    """Bounded autonomy: model proposes, local executor authorizes and verifies."""
    fig, spec, ax = schematic(height_mm=108)
    y, h = 76.0, 23.0

    node(ax, 4, y, 32, h, "Patient input", "record + 120-s PLETH")
    node(ax, 44, y, 37, h, "MODEL PLANNER", "DeepSeek function calling\nchooses next legal action",
         edge=MODEL, face=MODEL_FILL, title_color=MODEL, strong=True)
    node(ax, 90, y, 40, h, "LOCAL EXECUTOR", "recomputes legal actions\nauthorizes name and arguments",
         edge=LOCAL, face=LOCAL_FILL, title_color=LOCAL, strong=True)
    node(ax, 139, y, 37, h, "DETERMINISTIC TOOLS", "record · quality · PPG\nwindow · ASA rule")

    for x1, x2 in [(36, 44), (81, 90), (130, 139)]:
        arrow(ax, x1, y + h / 2, x2, y + h / 2, color=INK, lw=0.9)

    # Return path: tool outputs become minimized evidence for the next planning round.
    ax.plot([157.5, 157.5, 62.5], [76, 69.5, 69.5], color=FLOW, lw=0.8, zorder=3)
    arrow(ax, 62.5, 69.5, 62.5, 75.2, color=FLOW, lw=0.8)
    ax.text(110, 66.3, "tool results return as evidence; the next round recomputes legal actions",
            ha="center", va="center", color=SECONDARY, fontsize=7.3)

    # Result, verification and human boundary.
    y2, h2 = 38.0, 21.0
    xs = [4, 33.6, 63.2, 92.8, 122.4, 152.0]
    w = 24.0
    labels = [
        ("Evidence\ncomplete", None, FLOW, PAPER),
        ("Local\nauthoritative\nresult", None, LOCAL, LOCAL_FILL),
        ("Model\nexplanation\ndraft", None, MODEL, MODEL_FILL),
        ("Format +\nfact checks", None, LOCAL, LOCAL_FILL),
        ("Doctor\nconfirmation", None, LOCAL, LOCAL_FILL),
        ("Export", None, INK, PAPER),
    ]
    for x, (lab, sub, edge, face) in zip(xs, labels):
        node(ax, x, y2, w, h2, lab, sub, edge=edge, face=face, title_color=edge if edge != INK else INK,
             strong=True, lw=0.85)
    for x in xs[:-1]:
        arrow(ax, x + w, y2 + h2 / 2, x + w + 5.6, y2 + h2 / 2, color=INK, lw=0.8)

    # Two concise interpretation rules, using the same colours as the roles above.
    ax.add_patch(Rectangle((18, 25.0), 2.0, 2.0, facecolor=MODEL, edgecolor=MODEL, lw=0))
    ax.text(22, 26, "Model discretion: choose among currently legal actions, order and permitted arguments.",
            ha="left", va="center", color=INK, fontsize=7.7)
    ax.add_patch(Rectangle((18, 16.0), 2.0, 2.0, facecolor=LOCAL, edgecolor=LOCAL, lw=0))
    ax.text(22, 17, "Local authority: safety gates, authorization, deterministic calculation, checks and confirmation.",
            ha="left", va="center", color=INK, fontsize=7.7)
    ax.text(90, 7.5, "Planning limit: 10 rounds   ·   Draft repair limit: 2 attempts, then hide draft",
            ha="center", va="center", color=SECONDARY, fontsize=7.4)

    ns.save_all("fig2_architecture", fig, spec=spec)
    plt.close(fig)


def fig3():
    """PPG evidence chain, with reference leakage explicitly excluded."""
    fig, spec, ax = schematic(height_mm=82)
    y, h = 43.0, 24.0
    xs = [4, 33.6, 63.2, 92.8, 122.4, 152.0]
    w = 24.0
    labels = [
        ("120-s PLETH", "500 Hz\n60,000 samples"),
        ("13 candidates", "60 s each\n5-s step"),
        ("Rank windows", "quality, outliers\nhalf-window HR"),
        ("Selected window", "quality first\nstart-time tie-break"),
        ("Peak detection", "prominence 0.5\n0.4-s spacing"),
        ("Heart rate", "HR = 60N / T"),
    ]
    for x, (title, sub) in zip(xs, labels):
        is_selected = title == "Selected window"
        node(ax, x, y, w, h, title, sub,
             edge=MODEL if is_selected else FLOW,
             face=MODEL_FILL if is_selected else PAPER,
             title_color=MODEL if is_selected else INK,
             strong=is_selected)
    for x in xs[:-1]:
        arrow(ax, x + w, y + h / 2, x + w + 5.6, y + h / 2, color=INK, lw=0.8)

    # Two guards are placed as typographic notes rather than decorative cards.
    ax.plot([4, 176], [33.0, 33.0], color=RULE, lw=0.6)
    ax.plot([5, 5], [16.0, 26.0], color=WARM, lw=2.0)
    ax.text(9, 24.2, "Reference-blind window selection", color=WARM,
            ha="left", va="center", fontsize=8.2, fontweight="bold")
    ax.text(9, 18.8, "Monitor PLETH_HR and HR do not enter the ranking key.",
            color=INK, ha="left", va="center", fontsize=7.7)
    ax.plot([96, 96], [16.0, 26.0], color=LOCAL, lw=2.0)
    ax.text(100, 24.2, "Evaluation after selection", color=LOCAL,
            ha="left", va="center", fontsize=8.2, fontweight="bold")
    ax.text(100, 18.8, "Same-source PLETH_HR is used only to quantify difference.",
            color=INK, ha="left", va="center", fontsize=7.7)

    ns.save_all("fig3_ppg_pipeline", fig, spec=spec)
    plt.close(fig)


POLICY_ORDER = ["固定首窗", "仅信号质量", "质量+稳定性", "参考最优"]
POLICY_LABELS = [
    "Fixed first window",
    "Quality only",
    "Quality + stability\n(current)",
    "Reference-optimal\n(oracle only)",
]
POLICY_COLORS = ["#7B8791", "#79A7C2", "#0868AC", "#AAB2BA"]


def fig4(policy: pd.DataFrame):
    """Per-case distributions across strategies plus paired change from baseline."""
    fig, spec = ns.new_figure("double", height_mm=90, preset="readable", constrained=True)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.55, 1.0], wspace=0.33)
    ax_a = fig.add_subplot(gs[0, 0])
    ax_b = fig.add_subplot(gs[0, 1])

    # Panel a: one dot per case, with deterministic vertical spreading to avoid overlap.
    for row, policy_name in enumerate(POLICY_ORDER):
        vals = policy.loc[policy["策略"] == policy_name, "同源差"].to_numpy(float)
        vals_sorted = np.sort(vals)
        offsets = np.linspace(-0.19, 0.19, len(vals_sorted))
        if row == 3:
            ax_a.scatter(vals_sorted, row + offsets, s=19, marker="o",
                         facecolors="white", edgecolors=POLICY_COLORS[row], linewidths=0.8, zorder=3)
        else:
            ax_a.scatter(vals_sorted, row + offsets, s=20, marker="o",
                         facecolors=POLICY_COLORS[row], edgecolors="white", linewidths=0.35,
                         alpha=0.93, zorder=3)
        ax_a.scatter([vals_sorted.mean()], [row], marker="D", s=28, facecolors=INK,
                     edgecolors="white", linewidths=0.45, zorder=5)

    ax_a.axvline(3.0, color=WARM, lw=0.8, ls=(0, (4, 3)), zorder=0)
    ax_a.text(3.08, -0.43, "3 beats min$^{-1}$", color=WARM, ha="left", va="center", fontsize=7.3)
    ax_a.set_xlim(0, 9.8)
    ax_a.set_xticks([0, 3, 6, 9])
    ax_a.set_ylim(3.52, -0.68)
    ax_a.set_yticks(range(4))
    ax_a.set_yticklabels(POLICY_LABELS, fontsize=8)
    for label in ax_a.get_yticklabels():
        if "current" in label.get_text():
            label.set_color(POLICY_COLORS[2])
            label.set_fontweight("bold")
    ax_a.set_xlabel("Absolute HR difference (beats min$^{-1}$)")
    ns.clean_axes(ax_a, grid_axis="x")
    ax_a.tick_params(axis="y", length=0)

    # Panel b: paired within-case change, current minus fixed first window.
    wide = policy.pivot(index="波形ID", columns="策略", values="同源差")
    change = (wide["质量+稳定性"] - wide["固定首窗"]).sort_values(ascending=True)
    y = np.arange(len(change))
    for yi, value in zip(y, change.to_numpy()):
        color = POLICY_COLORS[2] if value < 0 else (WARM if value > 0 else "#9CA3AF")
        ax_b.plot([0, value], [yi, yi], color=color, lw=0.85, alpha=0.78, zorder=2)
        ax_b.scatter([value], [yi], s=19, color=color, edgecolors="white", linewidths=0.35, zorder=3)
    ax_b.axvline(0, color=INK, lw=0.7, zorder=1)
    ax_b.set_xlim(-9.0, 3.0)
    ax_b.set_xticks([-8, -4, 0, 2])
    ax_b.set_ylim(len(change) - 0.3, -0.7)
    ax_b.set_yticks([])
    ax_b.set_xlabel("Current − fixed first window\n(beats min$^{-1}$)")
    ns.clean_axes(ax_b, grid_axis="x")
    if hasattr(fig, "get_layout_engine") and fig.get_layout_engine() is not None:
        fig.get_layout_engine().set(w_pad=0.04, h_pad=0.04, rect=(0.0, 0.0, 1.0, 0.95))
    ns.label_panels(fig, [ax_a, ax_b])
    ns.save_all("fig4_policy_comparison", fig, spec=spec)
    plt.close(fig)


def fig5(policy: pd.DataFrame):
    """Per-case absolute difference under the current strategy."""
    fig, spec = ns.new_figure("double", height_mm=104, preset="readable", constrained=True)
    ax = fig.add_subplot(111)
    current = policy.loc[policy["策略"] == "质量+稳定性", ["波形ID", "同源差"]].copy()
    current = current.sort_values(["同源差", "波形ID"], ascending=[True, True]).reset_index(drop=True)
    y = np.arange(len(current))
    vals = current["同源差"].to_numpy(float)
    colors = [WARM if v > 3.0 else POLICY_COLORS[2] for v in vals]
    ax.hlines(y, 0, vals, color=RULE, lw=0.8, zorder=1)
    ax.scatter(vals, y, s=22, c=colors, edgecolors="white", linewidths=0.4, zorder=3)
    ax.axvline(3.0, color=WARM, lw=0.85, ls=(0, (4, 3)), zorder=0)
    for yi, value in zip(y, vals):
        if value > 3.0:
            ax.text(value + 0.10, yi, f"{value:.1f}", ha="left", va="center",
                    color=WARM, fontsize=7.4)
    ax.set_yticks(y)
    ax.set_yticklabels(current["波形ID"], fontsize=8.0)
    ax.set_ylim(len(y) - 0.25, -0.75)
    ax.set_xlim(0, 5.6)
    ax.set_xticks([0, 1, 2, 3, 4, 5])
    ax.set_xlabel("Selected-window absolute HR difference (beats min$^{-1}$)")
    ns.clean_axes(ax, grid_axis="x")
    ax.tick_params(axis="y", length=0)
    ax.text(4.20, 7.2, "18 / 20 ≤ 3 beats min$^{-1}$\nMaximum = 4.6",
            ha="left", va="center", color=INK, fontsize=8.1, linespacing=1.35)
    ns.save_all("fig5_case_differences", fig, spec=spec)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    policy = pd.read_csv(ROOT / "window_policy_comparison.csv")
    fig1()
    fig2()
    fig3()
    fig4(policy)
    fig5(policy)


if __name__ == "__main__":
    main()
