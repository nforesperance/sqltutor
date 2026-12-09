"""Build the documentation and check it against the code.

    python docs/build_docs.py [--page-out PATH]

Outputs
  docs/diagrams/*.svg        standalone SVGs (own light/dark style, for markdown viewers)
  docs/site/index.html       interactive architecture page (SVG sources inlined, themed by the page)
  docs/architecture.md       routes table between the ROUTES markers
  docs/pedagogy.md           theory table between the THEORIES markers

Checks (the build fails loudly when one fails)
  * every event type the code emits is documented in docs/data.md, and vice versa
  * every HTTP route is in the generated table (by construction) and every SVG source is used by the page
  * every theory pack covers levels 0-4
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SRC = DOCS / "diagrams" / "src"
PKG = ROOT / "backend" / "sqltutor"
THEORIES = PKG / "pedagogy" / "theories"
COURSE = PKG / "content" / "courses" / "intro_sql"

STANDALONE_STYLE = """<style>
.bg{fill:#ffffff}
.box{fill:#ffffff;stroke:#3a4856;stroke-width:1.2}
.box.ext{fill:#eceff2;stroke-dasharray:5 4}
.box.store{fill:#e9f0f4}
.box.person{fill:#eceff2}
.box.hot{fill:#e1f2ee;stroke:#0a7563;stroke-width:2}
.frame{fill:none;stroke:#7b8896;stroke-width:1.2;stroke-dasharray:3 4}
.t{font:13px 'IBM Plex Sans','Segoe UI',system-ui,sans-serif;fill:#16202a}
.t.s{font-size:11px;fill:#566372}
.t.b{font-weight:600}
.t.b.s{fill:#16202a}
.t.m{font:500 11px 'IBM Plex Mono',ui-monospace,Menlo,monospace;fill:#16202a}
.e{stroke:#3a4856;stroke-width:1.3;fill:none}
.e.d{stroke:#7b8896;stroke-dasharray:4 3}
.e.hot{stroke:#0a7563;stroke-width:2}
.ah{fill:#3a4856}.ahm{fill:#7b8896}.ahh{fill:#0a7563}
@media (prefers-color-scheme: dark){
.bg{fill:#151c22}
.box{fill:#151c22;stroke:#b9c4ce}
.box.ext,.box.person{fill:#1b242c}
.box.store{fill:#172129}
.box.hot{fill:#10302a;stroke:#3fc3a5}
.t,.t.b.s,.t.m{fill:#e2e7eb}
.t.s{fill:#9aa6b1}
.e{stroke:#b9c4ce}.e.d{stroke:#7d8a96}.e.hot{stroke:#3fc3a5}
.ah{fill:#b9c4ce}.ahm{fill:#7d8a96}.ahh{fill:#3fc3a5}
}
</style>"""


def fail(msg: str):
    print(f"BUILD FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def replace_block(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- {name}:BEGIN[^>]*-->)(.*?)(<!-- {name}:END -->)", re.S)
    if not pat.search(text):
        fail(f"marker block {name} not found")
    return pat.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(3)}", text)


# ------------------------------------------------------------------ facts from the code
def emitted_events() -> set[str]:
    out = set()
    for p in PKG.rglob("*.py"):
        out |= set(re.findall(r'log\(db, "([A-Z_]+)"', p.read_text(encoding="utf-8")))
    # client telemetry types are logged dynamically; the whitelist lives in service.TELEMETRY_TYPES
    m = re.search(r"^TELEMETRY_TYPES = \{(.*?)^\}", (PKG / "service.py").read_text(encoding="utf-8"), re.S | re.M)
    if not m:
        fail("TELEMETRY_TYPES not found in service.py")
    out |= set(re.findall(r'^\s*"([A-Z_]+)":', m.group(1), re.M))
    return out


def documented_events() -> list[tuple[str, str, str]]:
    rows = []
    for line in (DOCS / "data.md").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*`([A-Z_]+)`\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|$", line)
        if m:
            rows.append(m.groups())
    return rows


def routes() -> list[tuple[str, str, str]]:
    src = (PKG / "api" / "main.py").read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r'@app\.(get|post|put|delete)\("([^"]+)"[^)]*\)\s*\ndef (\w+)\(([^)]*)\)', src):
        method, path, fn, args = m.groups()
        if path == "/{path:path}":
            continue
        who = "teacher" if "current_teacher" in args else "learner" if "current_learner" in args else "public"
        out.append((method.upper(), path, who))
    if not out:
        fail("no routes found in api/main.py")
    return out


def theories() -> list[dict]:
    out = []
    for p in sorted(THEORIES.glob("*.yaml")):
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        moves = {int(k): v for k, v in d["moves"].items()}
        if set(moves) != {0, 1, 2, 3, 4}:
            fail(f"theory {d['id']} does not cover levels 0-4")
        d["moves"] = moves
        out.append(d)
    return out


def course_counts() -> dict:
    ex = yaml.safe_load((COURSE / "exercises.yaml").read_text(encoding="utf-8"))
    forms = yaml.safe_load((COURSE / "assessments.yaml").read_text(encoding="utf-8"))
    course = yaml.safe_load((COURSE / "course.yaml").read_text(encoding="utf-8"))
    pols = yaml.safe_load((COURSE / "policies.yaml").read_text(encoding="utf-8"))
    return {"N_EXERCISES": len(ex), "N_KCS": len(course["kcs"]), "N_POLICIES": len(pols),
            "N_REFS": len(ex) + sum(len(f["items"]) for f in forms)}


# ------------------------------------------------------------------ renderers
def theory_rows(ths):
    rows = []
    for t in ths:
        d = t.get("defaults", {})
        rows.append({"name": t["name"]["en"], "id": t["id"], "moves": [t["moves"][i] for i in range(5)],
                     "on_success": d.get("on_success", t.get("on_success", "confirm")),
                     "initiative": d.get("initiative", "reactive"), "gate": d.get("help_gate_attempts", 0),
                     "start": d.get("start_level", 1), "max": d.get("max_level", 4),
                     "rule": d.get("level_rule", "escalate"),
                     "source": short_cite((t.get("sources") or [""])[0])})
    return rows


def short_cite(ref: str) -> str:
    """'Collins, A., Brown, J. S., & Newman, S. E. (1989). ...' -> 'Collins et al. 1989'."""
    authors, _, rest = ref.partition("(")
    year = re.match(r"(\d{4})", rest)
    first = authors.split(",")[0].strip()
    many = authors.count(",") > 1 or "&" in authors
    return f"{first}{' et al.' if many else ''}{' ' + year.group(1) if year else ''}"


def theory_md(rows) -> str:
    head = "| Theory | L0 | L1 | L2 | L3 | L4 | On success | Initiative | Gate | Start–max | Level rule |\n" \
           "|---|---|---|---|---|---|---|---|---|---|---|"
    lines = [head]
    for r in rows:
        mv = " | ".join(f"`{m}`" for m in r["moves"])
        lines.append(f"| {r['name']} | {mv} | `{r['on_success']}` | {r['initiative']} | {r['gate']} | "
                     f"{r['start']}–{r['max']} | {r['rule']} |")
    return "\n".join(lines)


def theory_html(rows) -> str:
    e = html.escape
    th = "".join(f"<th>{h}</th>" for h in ["Theory", "Level 0", "Level 1", "Level 2", "Level 3", "Level 4",
                                             "On success", "Initiative", "Gate", "Start–max", "Level rule"])
    body = []
    for r in rows:
        cells = "".join(f'<td class="mv lv{i}">{e(m).replace("_", "_<wbr>")}</td>' for i, m in enumerate(r["moves"]))
        body.append(f"<tr><td><b>{e(r['name'])}</b><br><span class=\"hint\">{e(r['source'])}</span></td>{cells}"
                    f"<td class=\"mv\">{e(r['on_success'])}</td><td>{e(r['initiative'])}</td><td>{r['gate']}</td>"
                    f"<td>{r['start']}–{r['max']}</td><td>{e(r['rule'])}</td></tr>")
    return f"<table><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def routes_md(rs) -> str:
    return "\n".join(["| Method | Path | Caller |", "|---|---|---|"] +
                     [f"| {m} | `{p}` | {w} |" for m, p, w in rs])


def routes_html(rs) -> str:
    e = html.escape
    rows = "".join(f"<tr><td class=\"mv\">{m}</td><td class=\"mv\">{e(p)}</td><td>{w}</td></tr>" for m, p, w in rs)
    return f"<table><thead><tr><th>Method</th><th>Path</th><th>Caller</th></tr></thead><tbody>{rows}</tbody></table>"


def events_html(evs) -> str:
    e = html.escape
    rows = "".join(f"<tr><td class=\"mv\">{e(n)}</td><td>{e(w)}</td><td>{e(f)}</td></tr>" for n, w, f in evs)
    return f"<table><thead><tr><th>Event</th><th>When</th><th>Main fields</th></tr></thead><tbody>{rows}</tbody></table>"


def standalone(svg: str) -> str:
    vb = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
    if not vb:
        fail("SVG without a 0-based viewBox")
    w, h = vb.groups()
    return re.sub(r"(<svg[^>]*>)", lambda m: f'{m.group(1)}\n  {STANDALONE_STYLE}\n  '
                  f'<rect class="bg" x="0" y="0" width="{w}" height="{h}"/>', svg, count=1)


def build_tag() -> str:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        sha = "uncommitted"
    return f"{dt.date.today().isoformat()} · {sha}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--page-out", type=Path, action="append", default=[])
    a = ap.parse_args()

    emitted, documented = emitted_events(), documented_events()
    names = {n for n, _, _ in documented}
    if emitted - names:
        fail(f"events emitted by the code but missing from docs/data.md: {sorted(emitted - names)}")
    if names - emitted:
        fail(f"events documented in docs/data.md but never emitted: {sorted(names - emitted)}")

    rs = routes()
    ths = theory_rows(theories())
    counts = course_counts()

    arch = DOCS / "architecture.md"
    arch.write_text(replace_block(arch.read_text(encoding="utf-8"), "ROUTES", routes_md(rs)), encoding="utf-8")
    ped = DOCS / "pedagogy.md"
    ped.write_text(replace_block(ped.read_text(encoding="utf-8"), "THEORIES", theory_md(ths)), encoding="utf-8")

    sources = sorted(SRC.glob("*.svg"))
    page = (DOCS / "site" / "template.html").read_text(encoding="utf-8")
    for i, p in enumerate(sources, 1):
        svg = p.read_text(encoding="utf-8")
        (DOCS / "diagrams" / p.name).write_text(standalone(svg), encoding="utf-8")
        key = "{{SVG_%02d}}" % i
        if key not in page:
            fail(f"{p.name} is not used by the page ({key} missing)")
        page = page.replace(key, svg)
    subs = {**{k: str(v) for k, v in counts.items()}, "N_THEORIES": str(len(ths)), "N_EVENTS": str(len(documented)),
            "N_ROUTES": str(len(rs)), "BUILD": build_tag(), "THEORY_TABLE": theory_html(ths),
            "ROUTES_TABLE": routes_html(rs), "EVENTS_TABLE": events_html(documented)}
    for k, v in subs.items():
        page = page.replace("{{%s}}" % k, v)
    left = re.findall(r"\{\{[A-Z0-9_]+\}\}", page)
    if left:
        fail(f"unfilled placeholders in the page: {left}")
    out = DOCS / "site" / "index.html"
    out.write_text(page, encoding="utf-8")
    for extra in a.page_out:
        extra.write_text(page, encoding="utf-8")
    print(f"ok: {len(sources)} diagrams, {len(ths)} theories, {len(rs)} routes, {len(documented)} events -> {out}")


if __name__ == "__main__":
    main()
