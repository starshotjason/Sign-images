"""Rebuild the download facts that fetch() used to erase on later passes: which files are renditions, where
each file was downloaded from, and the Flickr licence evidence. DRY RUN unless --apply is given.

  python3 -I scripts/repair_sidecars.py                    # offline: which records lost their facts
  python3 -I scripts/repair_sidecars.py --lookup           # also ask Commons and Flickr; print the full plan
  python3 -I scripts/repair_sidecars.py --lookup --apply   # and write it

Reads metadata only; it never downloads a photo and never writes one. --lookup makes about 25 Commons API
requests and one Flickr page request per Flickr photo, two seconds apart. With --apply it writes
  <root>/ocr-signs/<cc>/*.source.json      downloaded_url, derivative, flickr, openverse_id
  <root>/ocr-signs/**/manifest.jsonl       derivative, and the last sentence of attribution
  <root>/ocr-signs/ATTRIBUTIONS.md         the same sentence, and the heading's claim about all files
  <root>/README.md                         the counts under "Image provenance"
  <root>/staging/<cc>/*.cand.json          the same facts, where a staging folder exists (the crawl machine);
                                           the old record is kept beside it as <key>.cand.json.before-repair
Repair staging as well as the published set: the next assemble + export rebuilds the set from staging.

A fact that cannot be established is written as not recorded, never guessed. Safe to run again: a later run
picks up what an earlier one had to leave.
"""
import argparse, collections, datetime, glob, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from provenance import (COMMONS_STEPS, COPIES_SENTENCE, FLICKR_OK, FLICKR_RENDITION, NOT_RECORDED, OLD_COPIES_SENTENCE,
                        commons_urls, copy_note, openverse_url, provenance_lines)

UA = "StarshotBot/1.0 (+https://starshotcapital.com)"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
CAMERA_NOTE = "location is where the photo was taken (Commons camera coordinates), not the target."

# ------------------------------------------------------------------ which records lost their facts
def published_lost(s):
    """A published sidecar whose download facts are gone. fetch() records the Commons address it used without
    the query string, so the candidate's own address in that field means the record was overwritten."""
    if s.get("derivative") == NOT_RECORDED: return True
    if s["source"] == "commons": return not s.get("derivative") and s.get("downloaded_url") == s["original_url"]
    return s["source"] == "flickr" and not s.get("flickr")

def staged_lost(c):
    """Every download sets `derivative`, if only to ''; a record without it was overwritten."""
    return c.get("source") in ("wikimedia_commons", "openverse") and c.get("derivative", NOT_RECORDED) == NOT_RECORDED

def label_key(rec, labels):
    """Key of the reviewed photo a published record came from ('c<Commons page id>', 'f<Openverse id>').
    The set does not carry it, but its lines and notes are copied from the label. None if not exactly one fits."""
    prefix = {"commons": "c", "flickr": "f"}[rec["source"]]
    notes = rec["notes"].removesuffix(CAMERA_NOTE).rstrip()
    hits = [k for k, v in labels.items() if k.startswith(prefix) and v.get("accept") and rec["lines"]
            and v.get("lines") == rec["lines"] and (v.get("notes") or "").rstrip() == notes]
    return hits[0] if len(hits) == 1 else None

# ------------------------------------------------------------------ what the file is
def settle_commons(width, height, size, original_url, info):
    """(derivative, downloaded_url) of a staged Commons file, given the source's own width/height/bytes."""
    if info and info.get("bytes") == size and {width, height} == {info["width"], info["height"]}:
        return "", original_url.split("?")[0]
    if info and width in COMMONS_STEPS and info["width"] > width and abs(height - width * info["height"] / info["width"]) <= 2:
        for url, deriv in commons_urls({"original_url": original_url, "width": info["width"], "height": info["height"]}):
            if f"/{width}px-" in url: return deriv, url
    return NOT_RECORDED, ""

def settle_flickr(width, height, openverse_id, page):
    """Openverse serves Flickr's 1024 px size, so a larger file is the original (its address is lost). A file of
    that size is a rendition when Flickr lists a larger one; otherwise it may be an original this small."""
    if max(width, height) > 1024: return "", ""
    if page and page["largest"] > 1024: return FLICKR_RENDITION, openverse_url(openverse_id) if openverse_id else ""
    return NOT_RECORDED, ""

# ------------------------------------------------------------------ metadata from the sources
def _get(session, url, params=None):
    for attempt in range(6):
        r = session.get(url, params=params, timeout=60)
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("retry-after") or ""
            time.sleep(min(int(ra) if ra.isdigit() else 20 * (attempt + 1), 300)); continue
        return r
    raise RuntimeError(f"giving up on {url}: HTTP {r.status_code}")

def commons_info(session, page_ids):
    """{page id: {width, height, bytes}} of the files that still exist. Raises on an API error."""
    out, ids = {}, sorted(set(page_ids))
    for i in range(0, len(ids), 50):
        for attempt in range(6):
            d = _get(session, COMMONS_API, {"action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
                                            "prop": "imageinfo", "iiprop": "size", "pageids": "|".join(ids[i:i + 50])}).json()
            if "error" not in d: break
            time.sleep(10)
        if "error" in d or "query" not in d: raise RuntimeError(f"Commons API: {json.dumps(d)[:300]}")
        for p in d["query"]["pages"]:
            ii = (p.get("imageinfo") or [None])[0]
            if ii: out[str(p["pageid"])] = {"width": ii["width"], "height": ii["height"], "bytes": ii["size"]}
        time.sleep(2)
    return out

def parse_flickr(html, url):
    """Licence, coordinates and largest listed size from a Flickr photo page, or None if it is not one."""
    lic = re.search(r'"license":(\d+)', html)
    if not lic: return None
    code = int(lic.group(1))
    g = re.search(r'"hasGeo":true,"latitude":(-?[\d.]+),"longitude":(-?[\d.]+)', html)
    own = re.search(r"/(\d+)/?$", url.split("?")[0])
    sizes = re.findall(r'"displayUrl":"[^"]*?(\d+)_[0-9a-f]+_\w+\.\w+","width":(\d+),"height":(\d+)', html)
    largest = max((max(int(w), int(h)) for pid, w, h in sizes if own and pid == own.group(1)), default=0)
    return {"largest": largest, "open": code in FLICKR_OK, "evidence": {
        "flickr_url": url, "flickr_license": FLICKR_OK.get(code), "flickr_license_code": code,
        "lat": float(g.group(1)) if g else None, "lon": float(g.group(2)) if g else None,
        "retrieved": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "retrieved_by": "repair_sidecars.py (the evidence read at download time was overwritten)"}}

def flickr_pages(session, urls):
    out = {}
    for u in sorted(set(urls)):
        r = _get(session, u)
        out[u] = parse_flickr(r.text, u) if r.status_code == 200 else None
        time.sleep(2)
    return out

# ------------------------------------------------------------------ plan
def load(path):
    with open(path, encoding="utf-8") as f: return json.load(f)

def read_jsonl(path):
    with open(path, encoding="utf-8") as f: return [json.loads(l) for l in f]

def find_items(root):
    """Every record that lost its facts, published and staged, in one shape."""
    items, labels = [], {}
    for r in read_jsonl(os.path.join(root, "ocr-signs", "manifest.jsonl")):
        path = os.path.join(root, "ocr-signs", r["file"] + ".source.json"); s = load(path)
        if not published_lost(s): continue
        cc = r["country"].lower(); lp = os.path.join(root, "labels", cc + ".json")
        if cc not in labels: labels[cc] = load(lp) if os.path.exists(lp) else {}
        items.append({"where": "published", "name": r["id"], "path": path, "source": s["source"], "key": label_key(r, labels[cc]),
                      "width": s["width"], "height": s["height"], "bytes": s["bytes"], "original_url": s["original_url"],
                      "page_url": s["source_url"], "license": r["license"]})
    for path in sorted(glob.glob(os.path.join(root, "staging", "*", "*.cand.json"))):
        c = load(path); img = path[:-len(".cand.json")] + (".png" if c.get("mime") == "image/png" else ".jpg")
        if not staged_lost(c) or not os.path.exists(img): continue
        items.append({"where": "staged", "name": os.path.relpath(path, root), "path": path, "key": c["key"],
                      "source": "commons" if c["source"] == "wikimedia_commons" else "flickr",
                      "width": c["width"], "height": c["height"], "bytes": os.path.getsize(img),
                      "original_url": c["original_url"], "page_url": c["page_url"], "license": c.get("license_norm")})
    return items

def plan(items, session=None):
    """Settle each item in place: derivative, downloaded_url, evidence, and `flag` for what a person should see."""
    infos = pages = {}
    if session:
        infos = commons_info(session, [i["key"][1:] for i in items if i["source"] == "commons" and i["key"]])
        pages = flickr_pages(session, [i["page_url"] for i in items if i["source"] == "flickr"])
    for i in items:
        i["evidence"], i["flag"] = None, ""
        if i["source"] == "commons":
            info = infos.get(i["key"][1:]) if i["key"] else None
            i["derivative"], i["downloaded_url"] = settle_commons(i["width"], i["height"], i["bytes"], i["original_url"], info)
            if session and not info: i["flag"] = "file no longer on Commons, or its page id is not known"
        else:
            page = pages.get(i["page_url"])
            i["derivative"], i["downloaded_url"] = settle_flickr(i["width"], i["height"], (i["key"] or "")[1:], page)
            if page and page["open"]:
                i["evidence"] = page["evidence"]
                if page["evidence"]["flickr_license"] != i["license"]:
                    i["flag"] = f"Flickr now says {page['evidence']['flickr_license']}, the record says {i['license']}"
            elif page: i["flag"] = f"Flickr licence is no longer an open one (code {page['evidence']['flickr_license_code']})"
            elif session: i["flag"] = "Flickr page is gone or unreadable"
    return items

# ------------------------------------------------------------------ changes, as {path: new text}
def sidecar_text(i):
    s = load(i["path"])
    s["downloaded_url"], s["derivative"] = i["downloaded_url"], i["derivative"]
    if i["where"] == "published":
        if i["evidence"]:
            s["flickr"] = i["evidence"]
            if i["key"]: s["openverse_id"] = i["key"][1:]
        return json.dumps(s, ensure_ascii=False, indent=2)
    if i["evidence"]:
        s["flickr_evidence"] = ev = i["evidence"]
        if ev["lat"] is not None: s["lat"], s["lon"], s["location_from"] = ev["lat"], ev["lon"], "flickr"
    return json.dumps(s, ensure_ascii=False, indent=1)

def replace_once(text, old, new, what):
    if text.count(old) != 1: raise RuntimeError(f"{what}: expected the old text once, found it {text.count(old)} times; nothing written")
    return text.replace(old, new)

def published_changes(root, items):
    """New text of the manifests, ATTRIBUTIONS.md and README.md. Lines of other records keep their bytes."""
    todo = {i["name"]: i for i in items if i["where"] == "published"}
    if not todo: return {}
    base = os.path.join(root, "ocr-signs"); out, before, after = {}, [], []
    attr_path = os.path.join(base, "ATTRIBUTIONS.md")
    with open(attr_path, encoding="utf-8") as f: credits = f.read()
    main = os.path.join(base, "manifest.jsonl")
    for path in [main] + sorted(glob.glob(os.path.join(base, "*", "manifest.jsonl"))):
        lines = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line); i = todo.get(r["id"])
                if path == main: before.append(dict(r))
                if i:
                    old_note, old = copy_note(r["derivative"]), r["attribution"]
                    if not old.endswith(old_note): raise RuntimeError(f"{r['id']}: attribution does not end as expected; nothing written")
                    r["derivative"] = i["derivative"]
                    r["attribution"] = old[:-len(old_note)] + copy_note(i["derivative"])
                    line = json.dumps(r, ensure_ascii=False) + "\n"
                    if path == main:
                        head = f"\n## {r['id']}\n\nFile: [{r['file']}]({r['file']})\n\n"
                        credits = replace_once(credits, head + old + "\n", head + r["attribution"] + "\n", "ATTRIBUTIONS.md " + r["id"])
                if path == main: after.append(r)
                lines.append(line)
        out[path] = "".join(lines)
    if COPIES_SENTENCE not in credits:
        credits = replace_once(credits, OLD_COPIES_SENTENCE, COPIES_SENTENCE, "ATTRIBUTIONS.md heading")
    out[attr_path] = credits
    readme = os.path.join(root, "README.md")
    with open(readme, encoding="utf-8") as f: text = f.read()
    out[readme] = replace_once(text, "\n".join(provenance_lines(before)) + "\n", "\n".join(provenance_lines(after)) + "\n", "README.md")
    return out

def read(path):
    with open(path, encoding="utf-8") as f: return f.read()

def write(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(text)
    os.replace(tmp, path)

def main(argv=None, session=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
    ap.add_argument("--lookup", action="store_true", help="ask Commons and Flickr for the facts (metadata only)")
    ap.add_argument("--apply", action="store_true", help="write the changes; needs --lookup")
    a = ap.parse_args(argv)
    if a.apply and not a.lookup: ap.error("--apply needs --lookup: without it most records could only be marked 'not recorded'")
    if a.lookup and session is None:
        import requests
        session = requests.Session(); session.headers["User-Agent"] = UA
    items = plan(find_items(a.root), session if a.lookup else None)
    n = collections.Counter((i["where"], i["source"], i["derivative"].split(" (")[0] or "original") for i in items)
    print(f"{len(items)} records lost their download facts" + ("" if a.lookup else " (offline: use --lookup to settle them)"))
    for (where, source, what), k in sorted(n.items()): print(f"  {where} {source}: {k} -> {what}")
    for i in items:
        if i["flag"]: print(f"  check {i['name']}: {i['flag']}")
    if not a.lookup: return items
    # Everything is worked out before the first write, so a surprise in any file leaves all of them as they were.
    changes = {i["path"]: sidecar_text(i) for i in items}
    changes.update(published_changes(a.root, items))
    changes = {p: text for p, text in changes.items() if read(p) != text}
    print(f"{'writing' if a.apply else 'DRY RUN, would write'} {len(changes)} files")
    if a.apply:
        for i in items:
            backup = i["path"] + ".before-repair"
            if i["where"] == "staged" and not os.path.exists(backup):
                write(backup, read(i["path"]))
        for path, text in changes.items(): write(path, text)
    return items

if __name__ == "__main__":
    main()
