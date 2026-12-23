"""Write the animated README banner: docs/banner-light.svg and docs/banner-dark.svg.

    python scripts/readme_banner.py

The pairs and scores are what the app answers for the retail-acquisition sample. If matching changes, update them.
Everything is CSS inside the SVG because GitHub shows README images without running scripts. The resting styles are the
finished picture, so people who ask for reduced motion see all five matches and no movement. Each banner paints its own
background, because the version GitHub shows follows the device setting, which can differ from the page's theme.
"""
import math
from pathlib import Path

SOURCES = ["EML_ADDR", "DOB", "LYLTY_TIER_CD", "CRT_DT", "OPT_IN_FLG"]
TARGETS = ["SIGNUP_DATE", "MARKETING_OPT_IN", "EMAIL_ADDRESS", "DATE_OF_BIRTH", "LOYALTY_TIER"]
MATCHES = [("CRT_DT", "SIGNUP_DATE", 97), ("OPT_IN_FLG", "MARKETING_OPT_IN", 95), ("EML_ADDR", "EMAIL_ADDRESS", 96),
           ("DOB", "DATE_OF_BIRTH", 97), ("LYLTY_TIER_CD", "LOYALTY_TIER", 97)]
THEMES = {
    "light": dict(page="#eff5f2", panel="#ffffff", line="#d3ddd9", ink="#14201b", muted="#5b6b65", accent="#0f6b55", needle="#ffffff", soft="#e1f1eb"),
    "dark": dict(page="#0b110f", panel="#131a18", line="#2a3632", ink="#e2ebe7", muted="#98a9a2", accent="#40b893", needle="#04110c", soft="#163a2f"),
}
LOOP, FIRST, STEP, ALL, FADE = 16.0, 0.8, 2.3, 12.5, 15.2  # seconds
CX, CY, LEFT, RIGHT = 500, 193, 320, 680


def row_y(i):
    return 101 + 46 * i


def frames(name, points):
    """Keyframes from (seconds, css) pairs."""
    return f"@keyframes {name}{{" + "".join(f"{t / LOOP * 100:.2f}%{{{css}}}" for t, css in points) + "}"


def banner(c):
    css, threads, rows = [], [], []
    needle = [(0, "transform:rotate(0deg)"), (FIRST, "transform:rotate(0deg)")]
    for n, (source, target, score) in enumerate(MATCHES):
        s, t, start = SOURCES.index(source), TARGETS.index(target), FIRST + STEP * n
        found = start + 1.15
        angle = -90 - math.degrees(math.atan2(row_y(s) - CY, CX - LEFT))
        before = float(needle[-1][1].split("(")[1].split("deg")[0])
        swing = 1 if angle > before else -1
        needle += [(start + 0.15, f"transform:rotate({before:.1f}deg)"), (start + 0.7, f"transform:rotate({angle + swing * 13:.1f}deg)"),
                   (start + 0.95, f"transform:rotate({angle - swing * 5:.1f}deg)"), (found, f"transform:rotate({angle:.1f}deg)")]
        hidden, shown = "opacity:0", "opacity:1"
        # Only the current pair is lit; finished threads dim until all five light up together at the end.
        done = min(start + STEP, ALL)
        lit = lambda a: [(0, hidden), (a, hidden), (a + 0.25, shown), (done, shown), (done + 0.3, hidden), (ALL + 0.3, hidden), (ALL + 0.7, shown), (FADE, shown), (LOOP, hidden)]
        css += [
            frames(f"ask{n}", lit(start)),
            frames(f"hit{n}", lit(found - 0.1)),
            frames(f"draw{n}", [(0, "stroke-dashoffset:1;opacity:0"), (found, "stroke-dashoffset:1;opacity:0"),
                                (found + 0.01, "stroke-dashoffset:1;opacity:1"), (found + 0.75, "stroke-dashoffset:0;opacity:1"), (done, "stroke-dashoffset:0;opacity:1"),
                                (done + 0.3, "stroke-dashoffset:0;opacity:.28"), (ALL + 0.3, "stroke-dashoffset:0;opacity:.28"), (ALL + 0.7, "stroke-dashoffset:0;opacity:1"),
                                (FADE, "stroke-dashoffset:0;opacity:1"), (LOOP, "stroke-dashoffset:0;opacity:0")]),
            frames(f"score{n}", [(0, hidden + ";transform:scale(.6)"), (found + 0.65, hidden + ";transform:scale(.6)"),
                                 (found + 0.85, shown + ";transform:scale(1.08)"), (found + 1, shown + ";transform:scale(1)"),
                                 (FADE, shown + ";transform:scale(1)"), (LOOP, hidden + ";transform:scale(1)")]),
            frames(f"open{n}", [(0, shown), (found + 0.6, shown), (found + 0.75, hidden), (FADE, hidden), (LOOP, shown)]),
        ]
        css += [f".{k}{n}{{animation-name:{k}{n}}}" for k in ("ask", "hit", "draw", "score", "open")]
        sy, ty = row_y(s), row_y(t)
        threads.append(f'<path class="thread a draw{n}" pathLength="1" d="M{LEFT} {sy}C{LEFT + 90} {sy} {CX - 100} {CY} {CX} {CY}S{RIGHT - 90} {ty} {RIGHT} {ty}"/>')
        rows.append(f'<rect class="lit a hit{n}" x="28" y="{sy - 19}" width="284" height="38" rx="8"/><circle class="dot a hit{n}" cx="{LEFT}" cy="{sy}" r="5"/>'
                    f'<rect class="lit a ask{n}" x="688" y="{ty - 19}" width="284" height="38" rx="8"/><circle class="dot a ask{n}" cx="{RIGHT}" cy="{ty}" r="5"/>'
                    f'<text class="open a open{n}" x="940" y="{ty + 6}">?</text><text class="score a score{n}" x="960" y="{ty + 6}">{score}%</text>')
    last = needle[-1][1]
    needle += [(FADE, last), (LOOP, "transform:rotate(0deg)")]
    css.append(frames("needle", needle))
    names = "".join(f'<text class="name" x="44" y="{row_y(i) + 6}">{s}</text>' for i, s in enumerate(SOURCES))
    names += "".join(f'<text class="name" x="704" y="{row_y(i) + 6}">{t}</text>' for i, t in enumerate(TARGETS))
    ticks = "".join(f'<path d="M{CX} {CY - 80}v{10 if i % 6 == 0 else 5}" transform="rotate({i * 15} {CX} {CY})"/>' for i in range(24) if abs(i % 12 - 6) > 1)  # gaps where the threads pass
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 336" role="img" aria-labelledby="t d">
<title id="t">Schema Compass</title>
<desc id="d">A compass needle finds the source column for each target field: {"; ".join(f"{s} feeds {t}, {p}% confidence" for s, t, p in MATCHES)}.</desc>
<style>
text{{font-family:system-ui,-apple-system,"Segoe UI",Helvetica,Arial,sans-serif;fill:{c["ink"]}}}
.word{{font-size:37px;font-weight:750;letter-spacing:-.8px;text-anchor:middle}}
.side{{font-size:17px;fill:{c["muted"]}}}
.name,.table{{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:18px}}
.table{{font-size:17px;font-weight:600}}
.page{{fill:{c["page"]};stroke:{c["line"]};stroke-width:1.5}}
.card{{fill:{c["panel"]};stroke:{c["line"]};stroke-width:1.5}}
.rule{{stroke:{c["line"]};stroke-width:1.5}}
.lit{{fill:{c["soft"]}}}
.dot,.disc{{fill:{c["accent"]}}}
.thread{{fill:none;stroke:{c["accent"]};stroke-width:2.5;stroke-linecap:round;stroke-dasharray:1}}
.score{{font-size:18px;font-weight:700;fill:{c["accent"]};text-anchor:end;transform-box:fill-box;transform-origin:center}}
.open{{font-size:18px;fill:{c["muted"]};text-anchor:middle;opacity:0}}
.ticks{{stroke:{c["muted"]};stroke-width:2;stroke-linecap:round}}
.needle{{transform-origin:{CX}px {CY}px;transform:{last.split(":")[1]};fill:{c["needle"]}}}
@media (prefers-reduced-motion:no-preference){{
.a{{animation:{LOOP:g}s ease-in-out infinite}}
.needle{{animation:needle {LOOP:g}s ease-in-out infinite}}
{chr(10).join(css)}
}}
</style>
<rect class="page" x="1" y="1" width="998" height="334" rx="18"/>
<rect class="card" x="20" y="24" width="300" height="292" rx="14"/><rect class="card" x="680" y="24" width="300" height="292" rx="14"/>
<text x="44" y="56"><tspan class="side">Source</tspan><tspan class="table" dx="10">CUST_MSTR</tspan></text>
<text x="704" y="56"><tspan class="side">Target</tspan><tspan class="table" dx="10">CUSTOMER_PROFILE</tspan></text>
<path class="rule" d="M20 74h300M680 74h300"/>
{"".join(threads)}
{"".join(rows)}
{names}
<text class="word" x="{CX}" y="68">Schema Compass</text>
<g class="ticks">{ticks}</g>
<circle class="disc" cx="{CX}" cy="{CY}" r="62"/>
<g class="needle"><path d="M{CX} {CY - 46}l17 46h-34z"/><path d="M{CX} {CY + 46}l17-46h-34z" opacity=".45"/></g>
</svg>
"""


if __name__ == "__main__":
    docs = Path(__file__).resolve().parent.parent / "docs"
    for theme, colors in THEMES.items():
        path = docs / f"banner-{theme}.svg"
        path.write_text(banner(colors), encoding="utf-8")
        print(path, f"{path.stat().st_size / 1024:.1f} KB")
