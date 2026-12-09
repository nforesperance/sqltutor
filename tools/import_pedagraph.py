"""Import principles (with provenance) from compiled pedagraph theory graphs
into the SQL tutor's theory packs.

    python tools/import_pedagraph.py --graphs ~/workspace/phd/tutor/study/prompts_g2 [--k 6]

For every pack that declares `pedagraph_graph: <name>`, the k highest-priority
principle nodes of <graphs>/<name>/graph.json replace the pack's `principles`.
Each keeps its source file and quote, so a principle shown to the LLM (or to a
reviewer) can be traced to the corpus passage it came from.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

PACKS = Path(__file__).resolve().parent.parent / "backend" / "sqltutor" / "pedagogy" / "theories"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--graphs", required=True, type=Path)
    ap.add_argument("--k", type=int, default=6)
    a = ap.parse_args()
    for pack_file in sorted(PACKS.glob("*.yaml")):
        pack = yaml.safe_load(pack_file.read_text(encoding="utf-8"))
        gname = pack.get("pedagraph_graph")
        if not gname:
            continue
        gfile = a.graphs / gname / "graph.json"
        if not gfile.exists():
            print(f"skip {pack['id']}: {gfile} not found")
            continue
        g = json.loads(gfile.read_text(encoding="utf-8"))
        # Node `priority` is not relevance (it ranks e.g. language-learning asides high).
        # Rank principles by how much tutoring behaviour hangs off them: edges to
        # moves count double, edges to strategies once.
        types = {n["id"]: n["type"] for n in g["nodes"]}
        score: dict[str, int] = {}
        for e in g["edges"]:
            for x, y in ((e["src"], e["dst"]), (e["dst"], e["src"])):
                if types.get(x) == "principle":
                    score[x] = score.get(x, 0) + {"move": 2, "strategy": 1}.get(types.get(y), 0)
        excluded = set(pack.get("exclude_principles") or [])
        nodes = [n for n in g["nodes"] if n["type"] == "principle" and n.get("provenance")
                 and score.get(n["id"], 0) > 0 and n["id"] not in excluded]
        nodes.sort(key=lambda n: (-score.get(n["id"], 0), n["id"]))
        pack["principles"] = [{
            "id": n["id"], "text": n["description"] or n["label"],
            "source": n["provenance"][0].get("source_file"),
            "quote": (n["provenance"][0].get("quote") or "")[:300],
        } for n in nodes[: a.k]]
        pack["pedagraph_built_at"] = g.get("built_at")
        pack_file.write_text(yaml.safe_dump(pack, allow_unicode=True, sort_keys=False, width=110),
                             encoding="utf-8")
        print(f"{pack['id']}: {len(pack['principles'])} principles from {gname}")


if __name__ == "__main__":
    main()
