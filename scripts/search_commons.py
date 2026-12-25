"""Stage 2: per country, pull candidate files from the sign categories via CirrusSearch deepcat,
plus keyword fallbacks. Writes cache/candidates/<ISO>.json (one record per file).

Every run goes through every country: replies come from cache/api, so only queries that failed or are new
reach Commons. A country with a failed query keeps the candidates it already had, and the run exits 1. A category too large for
Commons to look up in time fails on every run; its country then has the files of the top category."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from countries import COUNTRIES, priority, target
from search_commons_lib import records, run
from wm import ApiFailure

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CATS = json.load(open(os.path.join(ROOT, "cache", "categories.json")))
OUT = os.path.join(ROOT, "cache", "candidates"); os.makedirs(OUT, exist_ok=True)
ORDER = ["street_name_signs", "house_numbers", "address_signs", "shop_signs", "commercial_signs",
         "signboards", "storefronts", "street_signs", "signs"]

todo = sys.argv[1:] or None
incomplete = []
for iso, name, variants, script, income, langs in sorted(COUNTRIES, key=lambda c: -priority(c[3], c[4])):
    if todo and iso not in todo: continue
    path = os.path.join(OUT, iso + ".json")
    tgt = target(script, income); cands = {}; failed = []
    def search(query, how, offset=0):
        try: rs, warnings = run(query, how, offset=offset)
        except ApiFailure as e: failed.append(f"{how}: {e}"); rs, warnings = records(e.reply or {}, how), None
        if (warnings or {}).get("search"): print(f"  {iso} {how}: {warnings['search']}", flush=True)
        for r in rs: cands.setdefault(r["id"], r)
        return rs
    cats = CATS.get(iso, {})
    for kind in ORDER:
        if kind in cats:
            deepcat = f'deepcat:"{cats[kind]["cat"]}" filetype:bitmap'
            rs = search(deepcat, "deepcat:" + kind)
            if kind == "signs" and len(rs) == 50 and priority(script, income) >= 2:
                search(deepcat, "deepcat:signs", offset=50)
    if len(cands) < 3 * tgt:
        for q in [f'"street sign" "{name}" filetype:bitmap', f'shop sign "{name}" filetype:bitmap',
                  f'signboard "{name}" filetype:bitmap']:
            search(q, "keyword")
    if failed:
        incomplete.append(iso)
        if os.path.exists(path):
            for r in json.load(open(path)): cands.setdefault(r["id"], r)
    with open(path + ".tmp", "w") as f: json.dump(list(cands.values()), f, ensure_ascii=False, indent=0)
    os.replace(path + ".tmp", path)
    print(f"{iso} {name}: {len(cands)} candidates (cats: {', '.join(cats) or 'none'})"
          + (f"; INCOMPLETE, failed: {'; '.join(failed)}" if failed else ""), flush=True)
if incomplete: sys.exit(f"{len(incomplete)} countries incomplete, run again: {' '.join(incomplete)}")
