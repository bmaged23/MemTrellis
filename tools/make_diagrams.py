#!/usr/bin/env python3
"""
Draws the animated SVG diagrams used by the READMEs into docs/assets/.

Charts read their numbers from evaluation/results/, so they cannot drift from the measurements.
The SVGs are self-contained (dark card, system fonts), play on GitHub, and stand still when the reader prefers
reduced motion.

Usage:  python tools/make_diagrams.py [--check]     (--check fails if a committed diagram is out of date)
"""

import json
import sys
from html import escape
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
RESULTS = ROOT / "evaluation" / "results"

BG, PANEL, LINE = "#0f1419", "#171f29", "#2b3645"
TEXT, MUTED = "#f0f3f6", "#9aa7b4"
BLUE, AQUA, ORANGE, VIOLET, GREY = "#338ced", "#00a888", "#e76624", "#9887ef", "#566273"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"


def svg(width: int, height: int, label: str, body: str, css: str = "") -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{escape(label)}">
<title>{escape(label)}</title>
<style>
text {{ font-family: {FONT}; }}
.mono {{ font-family: {MONO}; }}
.flow {{ stroke-dasharray: 6 8; animation: flow 1.2s linear infinite; }}
@keyframes flow {{ to {{ stroke-dashoffset: -28; }} }}
{css}
@media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; }} .dot {{ display: none; }} }}
</style>
<rect width="{width}" height="{height}" rx="14" fill="{BG}"/>
{body}
</svg>
"""


def text(x: float, y: float, content: str, size: int = 14, fill: str = TEXT, weight: int = 400,
         anchor: str = "middle", cls: str = "") -> str:
    extra = f' class="{cls}"' if cls else ""
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
            f'text-anchor="{anchor}"{extra}>{escape(content)}</text>')


def box(x: int, y: int, w: int, h: int, title: str, sub: str = "", color: str = LINE, cls: str = "") -> str:
    middle = x + w / 2
    inner = text(middle, y + (h / 2 + 5 if not sub else h / 2 - 3), title, 15, TEXT, 600)
    if sub:
        inner += text(middle, y + h / 2 + 17, sub, 12, MUTED)
    extra = f' class="{cls}"' if cls else ""
    return (f'<g{extra}><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{PANEL}" stroke="{color}" '
            f'stroke-width="1.5"/>{inner}</g>')


def wire(path: str, color: str, seconds: float = 2.4, delay: float = 0.0) -> str:
    """A connector with flowing dashes and a dot travelling along it."""
    return (f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.8" class="flow" opacity="0.8"/>'
            f'<circle r="4.5" fill="{color}" class="dot"><animateMotion dur="{seconds}s" begin="{delay}s" '
            f'repeatCount="indefinite" path="{path}"/></circle>')


def hero() -> str:
    nodes = [(760, 52, BLUE), (836, 108, AQUA), (742, 150, VIOLET), (900, 56, ORANGE), (912, 160, BLUE),
             (680, 96, AQUA)]
    links = [(0, 1), (1, 2), (1, 3), (1, 4), (0, 5), (5, 2), (3, 4)]
    body = "".join(f'<path d="M{nodes[a][0]} {nodes[a][1]} L{nodes[b][0]} {nodes[b][1]}" stroke="{LINE}" '
                   f'stroke-width="1.5" class="flow"/>' for a, b in links)
    body += "".join(f'<circle cx="{x}" cy="{y}" r="9" fill="{c}" class="pulse" style="animation-delay:{i * 0.4}s"/>'
                    for i, (x, y, c) in enumerate(nodes))
    body += text(48, 90, "MemTrellis", 52, TEXT, 800, "start")
    body += text(50, 128, "Memory for AI agents: facts, summaries and the exact words", 21, MUTED, 400, "start")
    for i, (label, color) in enumerate((("Messages", BLUE), ("Facts", AQUA), ("Summaries", VIOLET),
                                        ("Exact recall", ORANGE))):
        x = 50 + i * 128
        body += (f'<rect x="{x}" y="150" width="116" height="30" rx="15" fill="{PANEL}" stroke="{color}"/>'
                 + text(x + 58, 170, label, 13, TEXT, 600))
    css = (".pulse { animation: pulse 2.8s ease-in-out infinite; transform-box: fill-box; transform-origin: center; }\n"
           "@keyframes pulse { 0%,100% { opacity: .55; transform: scale(.85); } 50% { opacity: 1; transform: scale(1.15); } }")
    return svg(960, 210, "MemTrellis: memory for AI agents. Facts, summaries and exact recall.", body, css)


def workflow() -> str:
    body = text(32, 38, "WRITE", 13, BLUE, 700, "start") + text(92, 38, "what happens when a message arrives", 13, MUTED, 400, "start")
    body += box(32, 62, 160, 70, "Message", "user / assistant", BLUE)
    body += box(268, 62, 190, 70, "Event ledger", "append-only, hash-chained", BLUE)
    body += box(560, 52, 180, 56, "Episodes", "summaries + vectors", VIOLET)
    body += box(560, 124, 180, 56, "Facts", "add, supersede, review", AQUA)
    body += box(806, 82, 122, 72, "SQLite", "survives restarts")
    body += wire("M192 97 L268 97", BLUE, 1.6)
    body += wire("M458 90 C505 90 505 80 560 80", VIOLET, 2.0, 0.5)
    body += wire("M458 104 C505 104 505 152 560 152", AQUA, 2.0, 0.9)
    body += wire("M740 80 C775 80 775 104 806 104", VIOLET, 1.8, 1.3)
    body += wire("M740 152 C775 152 775 134 806 134", AQUA, 1.8, 1.6)
    body += f'<path d="M32 214 H928" stroke="{LINE}"/>'
    body += text(32, 246, "READ", 13, ORANGE, 700, "start") + text(86, 246, "what happens when your agent asks", 13, MUTED, 400, "start")
    body += box(32, 300, 140, 70, "Question", "", ORANGE)
    body += box(232, 300, 150, 70, "Planner", "rules, model if unsure", ORANGE)
    body += box(454, 262, 200, 46, "Current facts", "", AQUA)
    body += box(454, 312, 200, 46, "Episode summaries", "", VIOLET)
    body += box(454, 362, 200, 46, "Exact original messages", "", BLUE)
    body += box(724, 300, 204, 70, "Prompt for your LLM", "token budget, safely wrapped", ORANGE)
    body += wire("M172 335 L232 335", ORANGE, 1.4)
    for i, (y, color) in enumerate(((285, AQUA), (335, VIOLET), (385, BLUE))):
        body += wire(f"M382 335 C418 335 418 {y} 454 {y}", color, 1.7, i * 0.5)
        body += wire(f"M654 {y} C690 {y} 690 335 724 335", color, 1.7, 0.9 + i * 0.5)
    return svg(960, 436, "Workflow. Write: a message goes to an append-only ledger, then into episodes and facts in "
               "SQLite. Read: a planner picks facts, summaries or exact messages and builds a bounded prompt.", body)


def planner() -> str:
    rows = [("\"Which database do we use now?\"", "Current facts", AQUA),
            ("\"Catch me up on the migration.\"", "Episode summaries", VIOLET),
            ("\"What exact command did I type?\"", "Original messages", BLUE)]
    body = text(480, 36, "The planner picks what each question needs", 18, TEXT, 700)
    body += box(386, 118, 188, 76, "Planner", "facts · summaries · exact", ORANGE)
    for i, (question, source, color) in enumerate(rows):
        y = 70 + i * 72
        path_in, path_out = f"M330 {y + 24} C358 {y + 24} 358 156 386 156", f"M574 156 C606 156 606 {y + 24} 638 {y + 24}"
        group = f'<g class="turn" style="animation-delay:{i * 3}s">'
        group += f'<rect x="32" y="{y}" width="298" height="48" rx="10" fill="{PANEL}" stroke="{color}" stroke-width="1.5"/>'
        group += text(181, y + 29, question, 14, TEXT, 500)
        group += f'<rect x="638" y="{y}" width="290" height="48" rx="10" fill="{PANEL}" stroke="{color}" stroke-width="1.5"/>'
        group += text(783, y + 29, source, 15, TEXT, 600)
        group += wire(path_in, color, 1.5) + wire(path_out, color, 1.5, 0.7)
        body += group + "</g>"
    css = (".turn { opacity: .62; animation: turn 9s ease-in-out infinite backwards; }\n"
           "@keyframes turn { 0%,30% { opacity: 1; } 38%,94% { opacity: .62; } 100% { opacity: 1; } }")
    return svg(960, 300, "The planner sends a current-value question to facts, an overview question to summaries, "
               "and a request for exact wording to the original messages.", body, css)


def pipeline() -> str:
    stages = [("Push", "to main or a tag", BLUE), ("Test", "Python 3.10, 3.12, 3.14", AQUA), ("Check", "lint, types, licenses", AQUA),
              ("Build", "package and image", VIOLET), ("Publish", "on version tags", ORANGE)]
    body = text(480, 36, "Every change is checked. Only version tags publish.", 18, TEXT, 700)
    for i, (title, sub, color) in enumerate(stages):
        x = 28 + i * 188
        body += f'<g class="step" style="animation-delay:{i * 0.8}s">{box(x, 62, 152, 70, title, sub, color)}</g>'
        if i < len(stages) - 1:
            body += wire(f"M{x + 152} 97 L{x + 188} 97", color, 1.2, i * 0.3)
    css = (".step rect { animation: step 4s ease-in-out infinite; animation-delay: inherit; }\n"
           "@keyframes step { 0%,40%,100% { stroke-width: 1.5; fill: #171f29; } 14% { stroke-width: 3.5; fill: #223044; } }")
    return svg(960, 160, "CI/CD pipeline: push, test, check, build, and publish only on version tags.", body, css)


Bar = Tuple[str, float, str]


def chart(title: str, note: str, groups: Sequence[Tuple[Optional[str], List[Bar]]], footer: str) -> str:
    """Horizontal bars on one 0-100% axis; bars grow once, values are printed beside them."""
    left, span, y = 330, 520, 76
    body = text(32, 36, title, 19, TEXT, 700, "start") + text(32, 58, note, 13, MUTED, 400, "start")
    body += ('<defs><linearGradient id="shine"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
             '<stop offset=".5" stop-color="#fff" stop-opacity=".35"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>'
             '</linearGradient></defs>')
    summary = [title]
    index = 0
    for heading, bars in groups:
        if heading:
            y += 12
            body += text(32, y + 8, heading, 13, TEXT, 700, "start")
            y += 22
        for name, value, color in bars:
            width = max(2.0, span * value)
            body += text(left - 14, y + 16, name, 13, MUTED, 400, "end")
            shape = (f"M{left} {y + 2} h{width - 4:.1f} a4 4 0 0 1 4 4 v12 a4 4 0 0 1 -4 4 "
                     f"h-{width - 4:.1f} z")
            body += f'<path d="{shape}" fill="{color}"/>'
            body += (f'<clipPath id="bar{index}"><path d="{shape}"/></clipPath><g clip-path="url(#bar{index})">'
                     f'<rect x="{left - 70}" y="{y}" width="60" height="26" fill="url(#shine)" class="sweep" '
                     f'style="animation-delay:{index * 0.18:.2f}s"/></g>')
            body += text(left + width + 10, y + 18, f"{value:.1%}", 13, TEXT, 700, "start")
            summary.append(f"{heading or ''} {name}: {value:.1%}".strip())
            y, index = y + 32, index + 1
    body += f'<path d="M{left} 72 V{y}" stroke="{LINE}"/>' + text(32, y + 28, footer, 12, MUTED, 400, "start")
    css = (".sweep { animation: sweep 3.6s ease-in-out infinite backwards; }\n"
           f"@keyframes sweep {{ 0% {{ transform: translateX(0); }} 60%,100% {{ transform: translateX({span + 140}px); }} }}")
    return svg(960, y + 48, ". ".join(summary), body, css)


def load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def charts() -> Dict[str, str]:
    sessions = load("retrieval/longmemeval-sessions.json")["overall"]
    evidence = load("retrieval/longmemeval-evidence-selection.json")
    linked = load("linked-facts/multi-step-planner-switch.json")["results"]
    default = evidence["chosen_on_dev"]["10"]
    out = {}
    out["chart-session-retrieval.svg"] = chart(
        "Finding the right conversations",
        f"All correct sessions among the top 5 · LongMemEval-S, {load('retrieval/longmemeval-sessions.json')['questions']} questions",
        [(None, [("Keyword search (BM25)", sessions["bm25"]["recall_all@5"], GREY),
                 ("Hybrid (both)", sessions["hybrid"]["recall_all@5"], GREY),
                 ("Embeddings (default)", sessions["embedding"]["recall_all@5"], BLUE)])],
        "Own scorer, retrieval only; not an official benchmark score.")
    out["chart-evidence-selection.svg"] = chart(
        "Putting the evidence in front of the model",
        f"All evidence messages selected · {evidence['test_questions']} held-out questions",
        [(None, [("Earlier default (5 messages)", evidence["test"]["similarity@5"]["all_evidence"], GREY),
                 ("10 messages, plain ranking", evidence["test"]["similarity@10"]["all_evidence"], GREY),
                 ("Current default", evidence["test"][default]["all_evidence"], BLUE)])],
        "Method chosen on separate questions. Own measure; answers are not scored here.")
    groups = []
    for key, label in (("multi_hop", "Linked facts"), ("conversation", "Ordinary conversations")):
        r = linked[key]
        groups.append((f"{label} ({r['n']} questions)", [("never search again", r["never"], GREY),
                                                         ("always search again", r["always"], VIOLET),
                                                         ("auto: planner decides", r["auto"], BLUE)]))
    out["chart-linked-facts.svg"] = chart(
        "Questions that need linked facts", "Needed text retrieved · live planner test", groups,
        "One planner model; retrieval only. multi_step is off by default.")
    return out


def diagrams() -> Dict[str, str]:
    return {"hero.svg": hero(), "workflow.svg": workflow(), "query-planner.svg": planner(),
            "ci-cd-pipeline.svg": pipeline(), **charts()}


def main(argv: List[str]) -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, content in diagrams().items():
        path = ASSETS / name
        if "--check" in argv:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                stale.append(name)
        else:
            path.write_text(content, encoding="utf-8")
            print("wrote", path.relative_to(ROOT))
    if stale:
        print("out of date (run python tools/make_diagrams.py):", ", ".join(stale))
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
