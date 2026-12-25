"""fetch() must keep what it recorded at download time, and assemble() must not call a file an original
when that record is missing."""
import io, json, os
import pytest
from PIL import Image

UPLOAD = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sign.jpg"
COMMONS = {"source": "wikimedia_commons", "id": 11, "key": "c11", "title": "File:Sign.jpg", "score": 5, "kind_guess": "sign",
           "page_url": "https://commons.wikimedia.org/wiki/File:Sign.jpg", "original_url": UPLOAD + "?utm_source=x",
           "width": 4000, "height": 3000, "bytes": 5000000, "mime": "image/jpeg", "license": "CC BY 4.0",
           "license_url": "https://creativecommons.org/licenses/by/4.0/", "license_norm": "CC BY 4.0", "author": "A",
           "lat": None, "lon": None, "categories": [], "found_by": "keyword"}
FLICKR = dict(COMMONS, source="openverse", provider="flickr", id="0a-1b", key="f0a-1b", title="Sign", author="B",
              page_url="https://www.flickr.com/photos/x/77", original_url="https://live.staticflickr.com/1/77_aa_b.jpg")


@pytest.fixture
def bs(project, monkeypatch):
    bs = project.load("build_set")
    monkeypatch.setattr(bs.time, "sleep", lambda s: None)
    monkeypatch.setattr(bs, "geo_mismatch", lambda iso, c: False)
    monkeypatch.setattr(bs, "load_regions", lambda: [])
    bs.downloads = []
    def get(url, path, patient=True):
        bs.downloads.append(url)
        size = (1920, 1440) if "1920px-" in url else (1024, 768)
        Image.new("RGB", size).save(path, "JPEG"); return b"x"
    monkeypatch.setattr(bs, "get", get)
    return bs


def ranked(bs, *cands):
    json.dump(list(cands), open(os.path.join(bs.RANKED, "AO.json"), "w"))

def side(bs, key):
    return os.path.join(bs.STAGE, "ao", key + ".cand.json")

def label(bs, *keys):
    json.dump({k: {"accept": True, "lines": [{"text": k}]} for k in keys}, open(os.path.join(bs.LABELS, "ao.json"), "w"))

def assembled(bs):
    bs.assemble()
    recs = [json.loads(l) for l in open(os.path.join(bs.OUT, "manifest.jsonl"))]
    return recs, [json.load(open(os.path.join(bs.OUT, r["file"] + ".source.json"))) for r in recs]


def test_commons_rendition_survives_later_passes(bs):
    ranked(bs, COMMONS); label(bs, "c11")
    bs.fetch({"AO"}); first = json.load(open(side(bs, "c11")))
    assert "1920px-Sign.jpg" in first["downloaded_url"] and "1920px-wide rendition" in first["derivative"]
    bs.fetch({"AO"}); bs.fetch({"AO"})
    assert json.load(open(side(bs, "c11"))) == first
    assert len(bs.downloads) == 1
    (rec,), (ev,) = assembled(bs)
    assert "1920px-wide rendition" in rec["derivative"] and "Unmodified" not in rec["attribution"]
    assert ev["downloaded_url"] == first["downloaded_url"]


def stage_flickr(bs, **changes):
    """A Flickr photo as fetch() staged it while it still read Flickr's pages."""
    rec = dict(FLICKR, width=1024, height=768, lat=1.5, lon=2.5, location_from="flickr",
               original_url="https://live.staticflickr.com/1/77_bb_o.jpg", downloaded_url="https://api.openverse.org/v1/images/0a-1b/thumb/",
               derivative="Flickr's published 1024 px 'large' rendition, served by the Openverse image API",
               flickr_evidence={"flickr_license": "CC BY 2.0", "lat": 1.5, "lon": 2.5}, **changes)
    path = side(bs, "f0a-1b"); os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (1024, 768)).save(photo(bs), "JPEG"); json.dump(rec, open(path, "w"))
    return rec

def photo(bs): return side(bs, "f0a-1b").replace(".cand.json", ".jpg")


def test_staged_flickr_photo_keeps_its_record(bs):
    first = stage_flickr(bs); data = open(photo(bs), "rb").read()
    ranked(bs, FLICKR); label(bs, "f0a-1b")
    bs.fetch({"AO"}); bs.fetch({"AO"})
    assert json.load(open(side(bs, "f0a-1b"))) == first and open(photo(bs), "rb").read() == data and not bs.downloads
    (rec,), (ev,) = assembled(bs)
    assert "Openverse image API" in rec["derivative"] and ev["flickr"]["flickr_license"] == "CC BY 2.0"
    assert ev["openverse_id"] == "0a-1b"


def test_new_flickr_candidates_are_left_out_and_counted(bs, capsys):
    stage_flickr(bs)
    ranked(bs, FLICKR, dict(FLICKR, id="2", key="f2"), dict(FLICKR, id="3", key="f3"), COMMONS,
           dict(FLICKR, id="4", key="f4", provider="stocksnap", page_url="https://stocksnap.io/photo/4"))
    bs.fetch({"AO"})
    assert sorted(f for f in os.listdir(os.path.dirname(side(bs, "x"))) if f.endswith(".json")) == ["c11.cand.json", "f0a-1b.cand.json"]
    assert len(bs.downloads) == 1 and "wikimedia" in bs.downloads[0]
    assert "; 2 new Flickr candidates left out" in capsys.readouterr().out


@pytest.mark.parametrize("size", [(1024, 768), (900, 700)])
def test_staged_flickr_photo_is_never_removed(bs, monkeypatch, size):
    """It cannot be downloaded again, so a full disk or a bad copy must not cost us the photo."""
    first = stage_flickr(bs); Image.new("RGB", size).save(photo(bs), "JPEG"); data = open(photo(bs), "rb").read()
    def full(*a): raise OSError("No space left on device")
    monkeypatch.setattr(bs, "review_copy", full); ranked(bs, FLICKR); bs.fetch({"AO"})
    assert open(photo(bs), "rb").read() == data and json.load(open(side(bs, "f0a-1b"))) == first


def test_flickr_photo_without_a_usable_record_is_left_alone(bs, capsys):
    stage_flickr(bs); open(side(bs, "f0a-1b"), "w").write('{"key": "f0a')
    ranked(bs, FLICKR); bs.fetch({"AO"})
    assert os.path.exists(photo(bs)) and open(side(bs, "f0a-1b")).read() == '{"key": "f0a' and not bs.downloads
    out = capsys.readouterr().out; assert "no usable record" in out and "left out" not in out


def test_later_pass_still_refreshes_ranking_fields(bs):
    ranked(bs, COMMONS); bs.fetch({"AO"})
    ranked(bs, dict(COMMONS, score=9, kind_guess="landmark")); bs.fetch({"AO"})
    c = json.load(open(side(bs, "c11")))
    assert (c["score"], c["kind_guess"]) == (9, "landmark") and "rendition" in c["derivative"]


@pytest.mark.parametrize("left", [None, '{"key": "c11", "deriv'])
def test_photo_without_a_usable_record_is_downloaded_again(bs, left):
    """A worker killed between the download and the record leaves a photo nobody can vouch for."""
    ranked(bs, COMMONS); os.makedirs(os.path.dirname(side(bs, "c11")))
    Image.new("RGB", (1920, 1440)).save(side(bs, "c11").replace(".cand.json", ".jpg"))
    if left: open(side(bs, "c11"), "w").write(left)
    bs.fetch({"AO"})
    assert len(bs.downloads) == 1 and "rendition" in json.load(open(side(bs, "c11")))["derivative"]


def test_overwritten_record_is_not_called_an_original(bs):
    ranked(bs, COMMONS); label(bs, "c11"); bs.fetch({"AO"})
    c = json.load(open(side(bs, "c11"))); del c["derivative"], c["downloaded_url"]
    json.dump(c, open(side(bs, "c11"), "w"))
    bs.fetch({"AO"})                                     # a later pass must not invent the missing facts either
    (rec,), (ev,) = assembled(bs)
    assert rec["derivative"].startswith("Not recorded") and "Unmodified" not in rec["attribution"]
    assert ev["derivative"] == rec["derivative"] and ev["downloaded_url"] == ""


def test_true_original_is_still_called_one(bs):
    ranked(bs, dict(COMMONS, width=1200, height=900)); label(bs, "c11"); bs.fetch({"AO"}); bs.fetch({"AO"})
    (rec,), (ev,) = assembled(bs)
    assert rec["derivative"] == "" and rec["attribution"].endswith("Unmodified original.") and ev["downloaded_url"] == UPLOAD


def test_credits_heading_does_not_claim_every_file_is_an_original(bs):
    ranked(bs, COMMONS); label(bs, "c11"); bs.fetch({"AO"}); bs.assemble()
    heading = open(os.path.join(bs.OUT, "ATTRIBUTIONS.md")).read().split("\n## ")[0]
    assert "byte-unmodified" not in heading and "original or a copy derived from it" in heading


def test_assemble_skips_a_record_cut_short(bs, capsys):
    ranked(bs, COMMONS); label(bs, "c11", "c12"); bs.fetch({"AO"}); open(side(bs, "c12"), "w").write('{"key": "c1')
    recs, _ = assembled(bs)
    assert len(recs) == 1 and "skipping c12.cand.json" in capsys.readouterr().out


def test_download_replaces_the_photo_in_one_step(project, monkeypatch, tmp_path):
    bs = project.load("build_set"); dst = tmp_path / "p.jpg"; dst.write_bytes(b"old")
    class R: status_code, content = 200, b"n" * 20000
    monkeypatch.setattr(bs.S, "get", lambda *a, **k: R); seen = []
    replace = os.replace
    monkeypatch.setattr(bs.os, "replace", lambda a, b: (seen.append(dst.read_bytes()), replace(a, b)))
    bs.get("https://x.example/p.jpg", str(dst))
    assert seen == [b"old"] and dst.read_bytes() == R.content
