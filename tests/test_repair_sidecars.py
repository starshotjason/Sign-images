"""The repair works on a made-up set in a temporary folder, with canned Commons and Flickr replies."""
import json, os
import pytest

UP = "https://upload.wikimedia.org/wikipedia/commons/a/ab/"
Q = "?utm_source=commons.wikimedia.org"
FL = "https://www.flickr.com/photos/x/"


def page(pid, largest, licence=4):
    return (f'"license":{licence},"sizes":{{"l":{{"displayUrl":"\\/\\/live.staticflickr.com\\/1\\/{pid}_aa_b.jpg","width":1024,"height":768}},'
            f'"k":{{"displayUrl":"\\/\\/live.staticflickr.com\\/1\\/{pid}_ab_k.jpg","width":{largest},"height":700}},'
            f'"x":{{"displayUrl":"\\/\\/live.staticflickr.com\\/1\\/999_ab_k.jpg","width":6000,"height":700}}}},'
            '"hasGeo":true,"latitude":1.5,"longitude":2.5')


class Reply:
    def __init__(self, body, status=200): self.body, self.status_code, self.headers = body, status, {}
    @property
    def text(self): return self.body
    def json(self): return self.body


class Session:
    """Commons: 11 and 12 are larger than our copy, 13 is our copy, 14 is gone. Flickr: see page()."""
    def __init__(self): self.calls, self.error, self.flickr = [], None, {}
    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        if "api.php" in url:
            if self.error: return Reply({"error": {"code": self.error}})
            info = {"11": (4000, 3000, 9), "12": (2560, 1920, 9), "13": (1024, 768, 500), "15": (4000, 3000, 9)}
            assert params["iilimit"] == "50"                    # the whole history, not only the current version
            return Reply({"query": {"pages": [
                {"pageid": int(i), "imageinfo": [dict(zip(("width", "height", "size"), info[i]))]} if i in info
                else {"pageid": int(i), "missing": True} for i in params["pageids"].split("|")]}})
        pid = url.rsplit("/", 1)[1]
        if pid in self.flickr: return self.flickr[pid]
        return {"21": Reply(page(21, 2048)), "22": Reply(page(22, 1024)), "23": Reply(page(23, 2048, licence=0)),
                "24": Reply("", 404)}[pid]


ROWS = [  # id, source, key, width, height, derivative already recorded
    ("ao-5001", "commons", "c11", 1920, 1440, ""), ("ao-5002", "commons", "c12", 1280, 960, ""),
    ("ao-5003", "commons", "c13", 1024, 768, ""), ("ao-5004", "commons", "c14", 1920, 1080, ""),
    ("ao-5005", "commons", "c15", 1920, 1440, "Wikimedia Commons standard 1920px-wide rendition (thumb.wikimedia.org)"),
    ("ao-5006", "flickr", "faa-21", 1024, 768, ""), ("ao-5007", "flickr", "faa-22", 1024, 768, ""),
    ("ao-5008", "flickr", "faa-23", 3000, 2000, ""), ("ao-5009", "flickr", "faa-24", 1024, 768, ""),
    ("ao-5010", "panoramax", "p1", 1200, 900, "crop 0,0,1200,900 of the 4000x3000 HD picture")]


@pytest.fixture
def made(project, monkeypatch):
    rs = project.load("repair_sidecars"); monkeypatch.setattr(rs.time, "sleep", lambda s: None)
    prov = project.load("provenance"); root = project.root; base = root / "ocr-signs"; (base / "ao").mkdir(parents=True)
    recs, labels = [], {}
    for rid, src, key, w, h, deriv in ROWS:
        n = key.split("-")[-1].lstrip("cfp")
        orig = f"{UP}S{n}.jpg{Q}" if src == "commons" else f"https://live.staticflickr.com/1/{n}_aa_b.jpg"
        url = f"https://thumb.example/1920px-S{n}.jpg" if deriv else orig
        lines, notes = [{"text": rid + "\u2028", "lang": "pt"}], "A plate."
        labels[key] = {"accept": True, "lines": lines, "notes": notes}
        rec = {"id": rid, "file": f"ao/{rid}.jpg", "source": src, "license": "CC BY 2.0", "country": "AO", "lines": lines,
               "notes": notes + " " + rs.CAMERA_NOTE, "derivative": deriv,
               "attribution": f"Photo: Zé, CC BY 2.0. {prov.copy_note(deriv)}"}
        recs.append(rec); (base / "ao" / f"{rid}.jpg").write_bytes(b"photo")
        side = {"source": src, "source_url": FL + n if src == "flickr" else "p", "original_url": orig, "bytes": 500,
                "width": w, "height": h, "downloaded_url": url, "derivative": deriv, "title": "é"}
        (base / "ao" / f"{rid}.jpg.source.json").write_text(json.dumps(side, ensure_ascii=False, indent=2))
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)
    (base / "manifest.jsonl").write_text(text); (base / "ao" / "manifest.jsonl").write_text(text)
    (base / "ATTRIBUTIONS.md").write_text("# Photo attributions\n\n" + prov.OLD_COPIES_SENTENCE + "\n" + "".join(
        f"\n## {r['id']}\n\nFile: [{r['file']}]({r['file']})\n\n{r['attribution']}\n" for r in recs))
    (root / "README.md").write_text("# T\n\n## Image provenance\n\nSome are renditions:\n\n" + "\n".join(prov.provenance_lines(recs)) + "\n\n## Coverage\n")
    (root / "labels").mkdir(exist_ok=True); (root / "labels" / "ao.json").write_text(json.dumps(labels))
    # the crawl machine's staging folder: one overwritten record, one good one
    st = root / "staging" / "ao"; st.mkdir(parents=True)
    for key, extra in (("c11", {}), ("c15", {"derivative": "", "downloaded_url": UP + "S15.jpg"})):
        (st / f"{key}.jpg").write_bytes(b"x" * 500)
        (st / f"{key}.cand.json").write_text(json.dumps(dict({"key": key, "source": "wikimedia_commons", "page_url": "p",
            "original_url": f"{UP}S{key[1:]}.jpg{Q}", "width": 1920, "height": 1440, "license_norm": "CC BY 4.0"}, **extra)))
    rs.root = root; rs.args = ["--root", str(root)]; rs.before = snapshot(root)
    return rs


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for d in ("ocr-signs", "staging", "labels") for p in (root / d).rglob("*")
            if p.is_file()} | {"README.md": (root / "README.md").read_bytes()}

def sidecar(rs, rid):
    return json.loads((rs.root / "ocr-signs" / "ao" / f"{rid}.jpg.source.json").read_text())


def test_offline_run_finds_the_records_and_writes_nothing(made, capsys):
    before = snapshot(made.root)
    items = made.main(made.args, session=Session())
    assert {i["name"] for i in items} == {r[0] for r in ROWS} - {"ao-5005", "ao-5010"} | {os.path.join("staging", "ao", "c11.cand.json")}
    assert snapshot(made.root) == before and "offline" in capsys.readouterr().out


def test_lookup_without_apply_is_a_dry_run(made, capsys):
    before = snapshot(made.root); made.main(made.args + ["--lookup"], session=Session())
    assert snapshot(made.root) == before and "DRY RUN" in capsys.readouterr().out


def test_apply_needs_lookup(made):
    before = snapshot(made.root)
    with pytest.raises(SystemExit): made.main(made.args + ["--apply"], session=Session())
    assert snapshot(made.root) == before


def test_apply_restores_facts_and_never_guesses(made, capsys):
    before = snapshot(made.root); made.main(made.args + ["--lookup", "--apply"], session=Session())
    out = capsys.readouterr().out; s = {r[0]: sidecar(made, r[0]) for r in ROWS}
    assert s["ao-5001"]["downloaded_url"] == "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/S11.jpg/1920px-S11.jpg"
    assert "1920px-wide rendition" in s["ao-5001"]["derivative"] and "1280px-wide rendition" in s["ao-5002"]["derivative"]
    assert (s["ao-5003"]["derivative"], s["ao-5003"]["downloaded_url"]) == ("", UP + "S13.jpg")      # really is the original
    for rid in ("ao-5004", "ao-5007", "ao-5009"):                                                     # cannot be known
        assert s[rid]["derivative"].startswith("Not recorded") and s[rid]["downloaded_url"] == ""
    assert "Openverse image API" in s["ao-5006"]["derivative"] and "/aa-21/" in s["ao-5006"]["downloaded_url"]
    assert s["ao-5006"]["flickr"]["flickr_license"] == "CC BY 2.0" and s["ao-5006"]["openverse_id"] == "aa-21"
    assert s["ao-5008"]["derivative"] == "" and "flickr" not in s["ao-5008"]                         # licence closed: no evidence
    assert "ao-5008: Flickr licence is no longer an open one" in out and "ao-5004: file no longer on Commons" in out

    after = snapshot(made.root); base = made.root / "ocr-signs"
    recs = {json.loads(l)["id"]: json.loads(l) for l in (base / "manifest.jsonl").read_text().split("\n")[:-1]}
    assert after["ocr-signs/manifest.jsonl"] == after["ocr-signs/ao/manifest.jsonl"]
    credits = (base / "ATTRIBUTIONS.md").read_text()
    for rid, r in recs.items():
        assert r["derivative"] == s[rid]["derivative"] and r["attribution"] in credits
        assert r["attribution"].endswith((r["derivative"] or "Unmodified original") + ".")
    assert credits.count("Unmodified original.") == 2 and "byte-unmodified" not in credits
    assert "- 2: original\n" in (made.root / "README.md").read_text()
    # photos, labels and records that were right keep every byte
    changed = {p for p in before if before[p] != after[p]}
    assert not [p for p in changed if p.endswith(".jpg") or p.startswith("labels") or "ao-5005" in p or "ao-5010" in p]
    old, new = before["ocr-signs/manifest.jsonl"].splitlines(), after["ocr-signs/manifest.jsonl"].splitlines()
    assert old[4] == new[4] and old[9] == new[9]


def test_apply_repairs_staging_and_keeps_the_old_record(made):
    before = snapshot(made.root); made.main(made.args + ["--lookup", "--apply"], session=Session()); after = snapshot(made.root)
    assert "1920px-wide rendition" in json.loads(after["staging/ao/c11.cand.json"])["derivative"]
    assert after["staging/ao/c11.cand.json.before-repair"] == before["staging/ao/c11.cand.json"]
    assert after["staging/ao/c15.cand.json"] == before["staging/ao/c15.cand.json"]


def test_second_run_changes_only_retrieval_times(made, capsys):
    made.main(made.args + ["--lookup", "--apply"], session=Session()); before = snapshot(made.root)
    items = made.main(made.args + ["--lookup", "--apply"], session=Session())
    assert {i["name"] for i in items} == {"ao-5004", "ao-5007", "ao-5008", "ao-5009"}                 # what stayed open
    changed = {p for p, b in snapshot(made.root).items() if b != before.get(p)}
    assert changed <= {"ocr-signs/ao/ao-5007.jpg.source.json"}


def test_commons_error_stops_before_any_write(made):
    before = snapshot(made.root); s = Session(); s.error = "readonly"
    with pytest.raises(RuntimeError, match="readonly"): made.main(made.args + ["--lookup", "--apply"], session=s)
    assert snapshot(made.root) == before


def test_unexpected_credits_stop_before_any_write(made):
    p = made.root / "ocr-signs" / "ATTRIBUTIONS.md"; p.write_text(p.read_text().replace("Photo: Zé", "Photo: Ze", 1))
    before = snapshot(made.root)
    with pytest.raises(RuntimeError, match="nothing written"): made.main(made.args + ["--lookup", "--apply"], session=Session())
    assert snapshot(made.root) == before


def test_label_key_refuses_an_ambiguous_match(made):
    rec = {"source": "commons", "lines": [{"text": "A"}], "notes": ""}
    one = {"accept": True, "lines": [{"text": "A"}], "notes": ""}
    assert made.label_key(rec, {"c1": one}) == "c1" and made.label_key(rec, {"c1": one, "c2": one}) is None


APPLY = ["--lookup", "--apply"]

def test_interrupted_run_is_completed_by_the_next(made, monkeypatch):
    whole = made.main(made.args + APPLY, session=Session()) and snapshot(made.root)
    for p, b in made.before.items(): (made.root / p).write_bytes(b)
    real, left = made.write, [9]
    def dies(path, text):
        left[0] -= 1
        if not left[0]: raise OSError("disk full")
        real(path, text)
    monkeypatch.setattr(made, "write", dies)
    with pytest.raises(OSError): made.main(made.args + APPLY, session=Session())
    monkeypatch.setattr(made, "write", real); made.main(made.args + APPLY, session=Session()); now = snapshot(made.root)
    for p in ("ocr-signs/manifest.jsonl", "ocr-signs/ao/manifest.jsonl", "ocr-signs/ATTRIBUTIONS.md", "README.md"): assert now[p] == whole[p], p


def test_crawl_machine_without_a_published_set(made):
    (made.root / "ocr-signs").rename(made.root / "ocr-signs-world"); (made.root / "README.md").unlink()
    made.main(made.args + APPLY, session=Session())
    assert "1920px-wide" in json.loads((made.root / "staging/ao/c11.cand.json").read_text())["derivative"]


def test_wrong_root_is_refused(made, tmp_path_factory):
    with pytest.raises(SystemExit, match="neither"): made.main(["--root", str(tmp_path_factory.mktemp("empty"))])


def test_later_failure_does_not_take_back_an_answer(made):
    s = Session(); s.flickr["21"] = Reply(page(21, 2048, licence=0)); made.main(made.args + APPLY, session=s)     # a rendition, no evidence
    first = sidecar(made, "ao-5006"); s.flickr["21"] = Reply("", 404); made.main(made.args + APPLY, session=s)
    assert sidecar(made, "ao-5006") == first and "rendition" in first["derivative"]


def test_staged_flickr_photo_without_evidence_is_asked_again(made):
    st = made.root / "staging" / "ao"; (st / "fz-21.jpg").write_bytes(b"x")
    rec = {"key": "fz-21", "id": "z-21", "source": "openverse", "page_url": FL + "21", "original_url": "o", "width": 3000, "height": 2000,
           "license_norm": "CC BY 2.0"}
    (st / "fz-21.cand.json").write_text(json.dumps(rec)); s = Session(); s.flickr["21"] = Reply("", 403)
    get = lambda: json.loads((st / "fz-21.cand.json").read_text())
    made.main(made.args + APPLY, session=s); assert get()["derivative"] == "" and "flickr_evidence" not in get()
    made.main(made.args + APPLY, session=Session())
    assert get()["derivative"] == "" and get()["flickr_evidence"]["flickr_license"] == "CC BY 2.0"
    assert (get()["lat"], get()["location_from"]) == (1.5, "flickr")


def test_record_cut_short_is_reported_and_left(made, capsys):
    p = made.root / "staging" / "ao" / "c15.cand.json"; p.write_text('{"key": "c1'); made.main(made.args + APPLY, session=Session())
    assert p.read_text() == '{"key": "c1' and "c15.cand.json: cut short" in capsys.readouterr().out


def test_every_version_of_a_commons_file_counts(made):
    old, new = {"width": 1920, "height": 1440, "bytes": 500}, {"width": 4000, "height": 3000, "bytes": 9}
    url = UP + "S.jpg" + Q
    assert made.settle_commons(1920, 1440, 500, url, [new, old]) == ("", UP + "S.jpg")         # we have the older original
    assert "1920px-wide" in made.settle_commons(1920, 1440, 77, url, [dict(new, height=2000), new])[0]
    assert made.settle_commons(1920, 1440, 77, url, [dict(new, height=2000)])[0] == made.NOT_RECORDED
