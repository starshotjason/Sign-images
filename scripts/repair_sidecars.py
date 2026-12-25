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
A root may hold either or both. The crawl machine has staging/ in the project folder and ocr-signs/ in the exported
repo: repair both (--root), because the next assemble + export rebuilds the published set from staging. Stop
fetch_loop.sh and fetch_zero.sh first: a running worker may write back a record it read before the repair.

A fact that cannot be established is written as not recorded, never guessed. Safe to run again, also after an
interrupted run: manifests, credits and README counts are brought in line with the sidecars every time.

Not restored in the published set: the Flickr original's own address (Flickr no longer shows it), and a photo's
location. Coordinates found on a Flickr page go into the `flickr` block only; the run says how many there are.
"""
import argparse, collections, datetime, glob, io, json, os, re, sys, time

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
    if c.get("source") == "openverse" and not c.get("flickr_evidence"): return True
    return c.get("source") in ("wikimedia_commons", "openverse") and c.get("derivative", NOT_RECORDED) == NOT_RECORDED

def established(record, staged):
    """(derivative, downloaded_url) when the record already holds a true answer, else None. In a published record
    "" proves nothing: it is what the bug left behind."""
    d = record.get("derivative", NOT_RECORDED)
    return (d, record.get("downloaded_url", "")) if d != NOT_RECORDED and (d or staged) else None

def label_key(rec, labels):
    """Key of the reviewed photo a published record came from ('c<Commons page id>', 'f<Openverse id>').
    The set does not carry it, but its lines and notes are copied from the label. None if not exactly one fits."""
    prefix = {"commons": "c", "flickr": "f"}[rec["source"]]
    notes = rec["notes"].removesuffix(CAMERA_NOTE).rstrip()
    hits = [k for k, v in labels.items() if k.startswith(prefix) and v.get("accept") and rec["lines"]
            and v.get("lines") == rec["lines"] and (v.get("notes") or "").rstrip() == notes]
    return hits[0] if len(hits) == 1 else None

# ------------------------------------------------------------------ what the file is
def settle_commons(width, height, size, original_url, versions):
    """(derivative, downloaded_url) of a Commons file, given width/height/bytes of every version the source has had."""
    if any(v["bytes"] == size and {width, height} == {v["width"], v["height"]} for v in versions):
        return "", original_url.split("?")[0]
    for v in versions:
        if width not in COMMONS_STEPS or v["width"] <= width or abs(height - width * v["height"] / v["width"]) > 2: continue
        for url, deriv in commons_urls({"original_url": original_url, "width": v["width"], "height": v["height"]}):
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
    """{page id: [{width, height, bytes} of every version]} of the files that still exist. Raises on an API error."""
    out, ids = {}, sorted(set(page_ids))
    for i in range(0, len(ids), 50):
        more = {}
        while more is not None:
            for attempt in range(6):
                d = _get(session, COMMONS_API, {"action": "query", "format": "json", "formatversion": "2", "maxlag": "5", "prop": "imageinfo",
                                                "iiprop": "size", "iilimit": "50", "pageids": "|".join(ids[i:i + 50]), **more}).json()
                if "error" not in d: break
                time.sleep(10)
            if "error" in d or "query" not in d: raise RuntimeError(f"Commons API: {json.dumps(d)[:300]}")
            for p in d["query"]["pages"]:
                for v in p.get("imageinfo") or []:
                    out.setdefault(str(p["pageid"]), []).append({"width": v["width"], "height": v["height"], "bytes": v["size"]})
            more = d.get("continue")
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
    items, labels, main = [], {}, os.path.join(root, "ocr-signs", "manifest.jsonl")
    if not os.path.exists(main) and not os.path.isdir(os.path.join(root, "staging")):
        raise SystemExit(f"neither ocr-signs/manifest.jsonl nor staging/ in {root}")
    for r in read_jsonl(main) if os.path.exists(main) else []:
        path = os.path.join(root, "ocr-signs", r["file"] + ".source.json"); s = load(path)
        if not published_lost(s): continue
        cc = r["country"].lower(); lp = os.path.join(root, "labels", cc + ".json")
        if cc not in labels: labels[cc] = load(lp) if os.path.exists(lp) else {}
        items.append({"where": "published", "name": r["id"], "path": path, "source": s["source"], "key": label_key(r, labels[cc]),
                      "width": s["width"], "height": s["height"], "bytes": s["bytes"], "original_url": s["original_url"],
                      "page_url": s["source_url"], "license": r["license"], "known": established(s, staged=False)})
    for path in sorted(glob.glob(os.path.join(root, "staging", "*", "*.cand.json"))):
        try: c = load(path)
        except ValueError:
            print(f"  check {os.path.relpath(path, root)}: cut short, skipped; fetch() will download the photo again"); continue
        img = path[:-len(".cand.json")] + (".png" if c.get("mime") == "image/png" else ".jpg")
        if not staged_lost(c) or not os.path.exists(img): continue
        items.append({"where": "staged", "name": os.path.relpath(path, root), "path": path, "key": c["key"],
                      "source": "commons" if c["source"] == "wikimedia_commons" else "flickr",
                      "width": c["width"], "height": c["height"], "bytes": os.path.getsize(img),
                      "original_url": c["original_url"], "page_url": c["page_url"], "license": c.get("license_norm"),
                      "known": established(c, staged=True)})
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
            versions = infos.get(i["key"][1:], []) if i["key"] else []
            i["derivative"], i["downloaded_url"] = settle_commons(i["width"], i["height"], i["bytes"], i["original_url"], versions)
            if session and not versions: i["flag"] = "file no longer on Commons, or its page id is not known"
        else:
            page = pages.get(i["page_url"])
            i["derivative"], i["downloaded_url"] = settle_flickr(i["width"], i["height"], (i["key"] or "")[1:], page)
            if page and page["open"]:
                i["evidence"] = page["evidence"]
                if page["evidence"]["flickr_license"] != i["license"]:
                    i["flag"] = f"Flickr now says {page['evidence']['flickr_license']}, the record says {i['license']}"
            elif page: i["flag"] = f"Flickr licence is no longer an open one (code {page['evidence']['flickr_license_code']})"
            elif session: i["flag"] = "Flickr page is gone or unreadable"
        if i["known"]: i["derivative"], i["downloaded_url"] = i["known"]      # an earlier answer is never taken back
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

def published_changes(root, items):
    """New text of the manifests, ATTRIBUTIONS.md and README.md: `derivative` as the sidecars will have it, and the
    sentences and counts that follow from it. Lines that already agree keep their bytes."""
    base = os.path.join(root, "ocr-signs"); main = os.path.join(base, "manifest.jsonl")
    if not os.path.exists(main): return {}
    settled = {i["name"]: i["derivative"] for i in items if i["where"] == "published"}
    out, after = {}, []
    attr_path = os.path.join(base, "ATTRIBUTIONS.md"); credits = read(attr_path)
    for path in [main] + sorted(glob.glob(os.path.join(base, "*", "manifest.jsonl"))):
        lines = []
        for line in io.StringIO(read(path)):      # by "\n" only: texts may hold other line separators
            r = json.loads(line); rid = r["id"]
            if rid not in settled: settled[rid] = load(os.path.join(base, r["file"] + ".source.json"))["derivative"]
            note, new = copy_note(r["derivative"]), copy_note(settled[rid])
            if not r["attribution"].endswith(note): raise RuntimeError(f"{rid}: attribution does not end as expected; nothing written")
            credit = r["attribution"][:-len(note)]
            if r["derivative"] != settled[rid]:
                r["derivative"], r["attribution"] = settled[rid], credit + new
                line = json.dumps(r, ensure_ascii=False) + "\n"
            if path == main:
                after.append(r)
                head = f"\n## {rid}\n\nFile: [{r['file']}]({r['file']})\n\n" + credit
                if credits.count(head) != 1: raise RuntimeError(f"ATTRIBUTIONS.md {rid}: credit not found once; nothing written")
                start = credits.index(head) + len(head)
                credits = credits[:start] + new + credits[credits.index("\n", start):]
            lines.append(line)
        out[path] = "".join(lines)
    if COPIES_SENTENCE not in credits and OLD_COPIES_SENTENCE not in credits:
        raise RuntimeError("ATTRIBUTIONS.md: heading not as expected; nothing written")
    out[attr_path] = credits.replace(OLD_COPIES_SENTENCE, COPIES_SENTENCE, 1)
    readme = os.path.join(root, "README.md")
    counts = "\n".join(provenance_lines(after)) + "\n"
    out[readme], n = re.subn(r"(?ms)(^## Image provenance\n.*?\n)(?:- \d+: [^\n]*\n)+", lambda m: m.group(1) + counts, read(readme), count=1)
    if n != 1: raise RuntimeError("README.md: no counts under 'Image provenance'; nothing written")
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
    unplaced = sum(1 for i in items if i["where"] == "published" and i["evidence"] and i["evidence"]["lat"] is not None)
    if unplaced: print(f"  {unplaced} published Flickr photos have coordinates on their page: kept in the sidecar's flickr block, "
                       "`location` left as it is")
    # Everything is worked out before the first write, so a surprise in any file leaves all of them as they were.
    changes = {i["path"]: sidecar_text(i) for i in items}
    changes.update(published_changes(a.root, items))
    changes = {p: text for p, text in changes.items() if read(p) != text}
    print(f"{'writing' if a.apply else 'DRY RUN, would write'} {len(changes)} files")
    if a.apply:
        for i in items:
            backup = i["path"] + ".before-repair"
            if i["where"] == "staged" and i["path"] in changes and not os.path.exists(backup): write(backup, read(i["path"]))
        for path, text in changes.items(): write(path, text)
    return items

if __name__ == "__main__":
    main()
