"""Render PHASE1-RUNBOOK.md to a printable Letter PDF (headless Chrome).

    uv run --with markdown python scripts/print_runbook.py [IN.md] [OUT.pdf]
"""

import html
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "PHASE1-RUNBOOK.md"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else SRC.with_suffix(".pdf")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

CSS = """
@page { size: Letter; margin: 0.55in 0.6in 0.6in;
  @bottom-left { content: "casefile · Phase 1 runbook"; font: 7.5pt -apple-system, "Helvetica Neue", sans-serif; color: #777; }
  @bottom-right { content: counter(page) " / " counter(pages); font: 7.5pt -apple-system, "Helvetica Neue", sans-serif; color: #777; } }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font: 9.6pt/1.42 -apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif; color: #111; margin: 0; }
h1 { font-size: 17pt; line-height: 1.2; margin: 0 0 2pt; letter-spacing: -0.2pt; }
.meta { color: #555; font-size: 8.5pt; margin: 0 0 10pt; padding-bottom: 6pt; border-bottom: 2pt solid #111; }
h2 { font-size: 11.5pt; margin: 14pt 0 5pt; padding: 3pt 0 3pt 7pt; border-left: 3.5pt solid #111;
     background: #f0f0f0; break-after: avoid; page-break-after: avoid; }
h2 + * { break-before: avoid; }
p { margin: 4pt 0 5pt; }
p:has(+ ul) { break-after: avoid; }
ul { margin: 3pt 0 7pt; padding-left: 15pt; }
li { margin: 2.5pt 0; break-inside: avoid; page-break-inside: avoid; }
li.task { list-style: none; position: relative; padding-left: 3pt; }
li.task::before { content: ""; position: absolute; left: -14pt; top: 1.6pt; width: 9.5pt; height: 9.5pt;
     border: 1.1pt solid #111; border-radius: 1.5pt; background: #fff; }
code { font: 8.2pt/1.35 Menlo, Consolas, monospace; font-variant-ligatures: none; background: #f1f1f1; border: 0.5pt solid #ddd;
     border-radius: 2pt; padding: 0 2.5pt; overflow-wrap: anywhere; word-break: break-word; -webkit-box-decoration-break: clone; }
strong { font-weight: 650; }
.who { display: inline-block; font: 650 6.8pt/1 -apple-system, "Helvetica Neue", sans-serif; letter-spacing: 0.5pt;
     text-transform: uppercase; padding: 2pt 4pt 1.6pt; border-radius: 6pt; margin-right: 4pt; vertical-align: 1pt; white-space: nowrap; }
.who.you { background: #111; color: #fff; border: 0.8pt solid #111; }
.who.agent { background: #fff; color: #111; border: 0.8pt solid #111; }
.pair { white-space: nowrap; margin-right: 4pt; }
.pair .who { margin-right: 0; }
.pair .arrow { font-size: 8pt; font-weight: 700; margin: 0 2pt; }
.who .when { text-transform: none; letter-spacing: 0; font-weight: 500; opacity: .85; }
table { border-collapse: collapse; width: 100%; margin: 5pt 0 9pt; font-size: 8.8pt; break-inside: avoid; }
th, td { border: 0.6pt solid #999; padding: 3.5pt 5pt; text-align: left; vertical-align: top; }
th { background: #e6e6e6; font-weight: 650; }
hr { border: 0; border-top: 0.8pt solid #bbb; margin: 10pt 0; }
.legend { display: flex; gap: 14pt; flex-wrap: wrap; font-size: 8.5pt; margin: 2pt 0 8pt; }
"""


def preprocess(md: str) -> str:
    # python-markdown needs a blank line before a list that follows a paragraph line
    out: list[str] = []
    for line in md.splitlines():
        is_item = re.match(r"^- ", line)
        if is_item and out and out[-1].strip() and not re.match(r"^(- |\s+)", out[-1]):
            out.append("")
        out.append(line)
    return "\n".join(out) + "\n"


def badge(m: re.Match) -> str:
    label = m.group(1)
    who, _, when = label.partition(",")
    who, _, paren = who.partition(" (")
    when = (when.strip() or paren.rstrip(")")).strip()
    extra = f' <span class="when">{html.escape(when)}</span>' if when else ""
    if "→" in who:
        return (f'<span class="pair"><span class="who you">You</span><span class="arrow">→</span>'
                f'<span class="who agent">Agent{extra}</span></span>')
    cls = "you" if who.strip() == "You" else "agent"
    return f'<span class="who {cls}">{html.escape(who.strip())}{extra}</span>'


def render(md: str) -> str:
    title_line, _, rest = md.partition("\n")
    body = markdown.markdown(preprocess(rest), extensions=["tables"])
    body = re.sub(r"<li>\s*(?:<p>)?\[ \]\s*", lambda m: m.group(0).replace("[ ]", "").replace("<li>", '<li class="task">'), body)
    body = re.sub(r"<strong>((?:You|Agent)[^<]{0,40}?):</strong>", badge, body)
    # the legend bullets at the top: show the badge itself
    body = re.sub(r"<li><strong>(You|Agent|You → Agent)</strong>:", lambda m: "<li>" + badge(re.match(r"(.*)", m.group(1))) + "", body)
    title = html.escape(title_line.lstrip("# ").strip())
    meta = f"Printed {date.today():%B %-d, %Y} · from casefile/PHASE1-RUNBOOK.md · tick the boxes as you go"
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>{CSS}</style>'
            f'</head><body><h1>{title}</h1><p class="meta">{meta}</p>{body}</body></html>')


def main() -> None:
    page = render(SRC.read_text())
    with tempfile.TemporaryDirectory() as d:
        h = Path(d) / "runbook.html"
        h.write_text(page)
        subprocess.run([CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={OUT}", h.as_uri()], check=True, capture_output=True)
    print(OUT)


if __name__ == "__main__":
    main()
