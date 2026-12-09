"""Draw a dataset's relational model as an SVG, in the notation of the course diagrams.

    python tools/dataset_diagram.py backend/sqltutor/content/datasets/centre_sportif.yaml \
        --layout "Activite=1,0 Saison=0,1 Groupe=1,1 Moniteur=2,1 Membre=0,2 Inscription=1,2" \
        --out backend/sqltutor/content/datasets/assets/centre_sportif-modele.svg

Each table is a box (name, then one line per column: key marker, name, Oracle type, N when the column
accepts NULL; primary-key columns in bold, foreign-key columns in italics). Each foreign key, single or
composite, is a line from the referencing table (crow's foot: many) to the referenced one (bar: one).
`--layout` places tables on a grid (column,row); lines run between facing edges, so put related tables
side by side or one above the other.
"""
from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

import yaml

BOX_W, HEAD_H, ROW_H, PAD = 270, 26, 20, 10
GAP_X, GAP_Y, MARGIN = 90, 70, 20
FILL, HEAD, STROKE, INK, MUTED, LINE = "#f8c99a", "#f3b47a", "#9a5b24", "#1d1d1d", "#5c4630", "#5a5a5a"


def oracle_type(c: dict) -> str:
    t = c["type"]
    if t == "text":
        return f"varchar({c['size']})" if c.get("size") else "varchar"
    return {"int": "integer", "real": "number", "date": "date"}.get(t, t)


def links(tables: list[dict]) -> list[tuple[str, str, list[str]]]:
    """(child, parent, child columns) for every foreign key."""
    out = []
    for t in tables:
        for c in t["columns"]:
            if c.get("references"):
                out.append((t["name"], c["references"].split(".")[0], [c["name"]]))
        for fk in t.get("foreign_keys", []):
            out.append((t["name"], fk["references"], fk["columns"]))
    return out


def draw(ds: dict, layout: dict[str, tuple[int, int]]) -> str:
    tables = ds["tables"]
    missing = [t["name"] for t in tables if t["name"] not in layout]
    if missing:
        raise SystemExit(f"--layout lacks: {', '.join(missing)}")
    fk_cols = {(ch, col.lower()) for ch, _, cols in links(tables) for col in cols}
    heights = {t["name"]: HEAD_H + ROW_H * len(t["columns"]) + PAD // 2 for t in tables}
    n_rows = max(r for _, r in layout.values()) + 1
    row_h = [max([heights[n] for n, (_, r) in layout.items() if r == k] or [0]) for k in range(n_rows)]
    row_y = [MARGIN + sum(row_h[:k]) + GAP_Y * k for k in range(n_rows)]
    box = {}
    for t in tables:
        c, r = layout[t["name"]]
        box[t["name"]] = (MARGIN + c * (BOX_W + GAP_X), row_y[r], BOX_W, heights[t["name"]])
    width = max(x + w for x, _, w, _ in box.values()) + MARGIN
    height = max(y + h for _, y, _, h in box.values()) + MARGIN

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           f'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12">',
           f'<title>{html.escape(ds["title"]["fr"] if isinstance(ds["title"], dict) else ds["title"])}</title>',
           f'<rect width="{width}" height="{height}" fill="#ffffff"/>']

    # relationships first, under the boxes
    for child, parent, _cols in links(tables):
        out.append(connector(box[child], box[parent]))

    for t in tables:
        x, y, w, h = box[t["name"]]
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{FILL}" stroke="{STROKE}" stroke-width="1.4"/>')
        out.append(f'<path d="M{x} {y + 9} a9 9 0 0 1 9 -9 h{w - 18} a9 9 0 0 1 9 9 v{HEAD_H - 9} h{-w} z" fill="{HEAD}"/>')
        out.append(f'<line x1="{x}" y1="{y + HEAD_H}" x2="{x + w}" y2="{y + HEAD_H}" stroke="{STROKE}"/>')
        out.append(f'<text x="{x + w / 2}" y="{y + 17}" text-anchor="middle" font-size="13" fill="{INK}">{html.escape(t["name"])}</text>')
        for i, c in enumerate(t["columns"]):
            cy = y + HEAD_H + ROW_H * i + 14
            pk, fk = c.get("pk"), (t["name"], c["name"].lower()) in fk_cols
            marker = "PK FK" if pk and fk else "PK" if pk else "FK" if fk else ""
            style = (' font-weight="700"' if pk else "") + (' font-style="italic"' if fk else "")
            if marker:
                out.append(f'<text x="{x + 8}" y="{cy}" font-size="9" font-weight="700" fill="{STROKE}">{marker}</text>')
            out.append(f'<text x="{x + 46}" y="{cy}" fill="{INK}"{style}>{html.escape(c["name"])}</text>')
            out.append(f'<text x="{x + 160}" y="{cy}" fill="{MUTED}"{style}>{html.escape(oracle_type(c))}</text>')
            if c.get("nullable", True) and not pk:
                out.append(f'<rect x="{x + w - 22}" y="{cy - 10}" width="12" height="13" fill="#fff" stroke="{INK}" stroke-width=".8"/>'
                           f'<text x="{x + w - 16}" y="{cy}" text-anchor="middle" font-size="10" font-weight="700" fill="{INK}">N</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def connector(child, parent) -> str:
    """An orthogonal line between facing edges: crow's foot at the child, a bar at the parent."""
    cx, cy, cw, ch = child
    px, py, pw, ph = parent
    if cx >= px + pw or px >= cx + cw:            # side by side
        left = cx > px
        x1 = cx if left else cx + cw
        x2 = px + pw if left else px
        y1 = y2 = (max(cy, py) + min(cy + ch, py + ph)) / 2 if (cy < py + ph and py < cy + ch) else None
        if y1 is None:
            y1, y2 = cy + ch / 2, py + ph / 2
        mid = (x1 + x2) / 2
        d = f"M{x1} {y1} H{mid} V{y2} H{x2}"
        s = -1 if left else 1                      # direction away from the child
        foot = (f"M{x1} {y1 - 7} L{x1 + 12 * s} {y1} L{x1} {y1 + 7} M{x1 + 12 * s} {y1 - 7} V{y1 + 7}")
        bar = f"M{x2 - 10 * s} {y2 - 7} V{y2 + 7}"
    else:                                          # one above the other
        up = cy > py
        y1 = cy if up else cy + ch
        y2 = py + ph if up else py
        lo, hi = max(cx, px), min(cx + cw, px + pw)
        x1 = x2 = (lo + hi) / 2
        mid = (y1 + y2) / 2
        d = f"M{x1} {y1} V{mid} H{x2} V{y2}"
        s = -1 if up else 1
        foot = (f"M{x1 - 7} {y1} L{x1} {y1 + 12 * s} L{x1 + 7} {y1} M{x1 - 7} {y1 + 12 * s} H{x1 + 7}")
        bar = f"M{x2 - 7} {y2 - 10 * s} H{x2 + 7}"
    return (f'<path d="{d}" fill="none" stroke="{LINE}" stroke-width="1.3" stroke-dasharray="5 3"/>'
            f'<path d="{foot} {bar}" fill="none" stroke="{LINE}" stroke-width="1.3"/>')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dataset", type=Path)
    ap.add_argument("--layout", required=True, help='"Table=col,row Table=col,row ..."')
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    ds = yaml.safe_load(a.dataset.read_text(encoding="utf-8"))
    layout = {}
    for part in a.layout.split():
        name, pos = part.split("=")
        c, r = pos.split(",")
        layout[name] = (int(c), int(r))
    a.out.write_text(draw(ds, layout), encoding="utf-8")
    print(f"{a.out}: {len(ds['tables'])} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
