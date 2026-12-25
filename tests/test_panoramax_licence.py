"""A Panoramax picture is published under the licence it carries, or not at all."""
import json, os
import pytest
from PIL import Image


def feature(pid, licence=None, link=None):
    f = {"id": pid, "collection": "s-" + pid, "geometry": {"coordinates": [1.0, 2.0]}, "links": [],
         "assets": {"sd": {"href": "https://p.example/sd"}, "hd": {"href": "https://p.example/hd"}},
         "properties": {"geovisio:producer": "someone", "datetime": "2025-10-31T11:00:00Z"}}
    if licence: f["properties"]["license"] = licence
    if link: f["links"].append({"rel": "license", "title": link, "href": "https://p.example/licence"})
    return f


@pytest.fixture
def sl(project, monkeypatch):
    sl = project.load("search_streetlevel")
    monkeypatch.setattr(sl, "probe_reachable", lambda host: True)
    return sl


def staged(sl, f):
    fr = sl.pmx_frame(f, "Town"); ok = sl.stage("fr", fr, Image.new("RGB", (1200, 900)), "crop", 5.0, ["RUE A"])
    side = os.path.join(sl.STAGE, "fr", fr["key"] + ".cand.json")
    return ok, json.load(open(side)) if os.path.exists(side) else None


@pytest.mark.parametrize("published, name, url", [
    ("etalab-2.0", "Licence Ouverte 2.0", "etalab"), ("CC-BY-SA-4.0", "CC BY-SA 4.0", "/by-sa/4.0/"),
    ("CC-BY-4.0", "CC BY 4.0", "/by/4.0/"), ("CC0-1.0", "CC0 1.0", "/zero/1.0/")])
def test_picture_keeps_its_own_licence(sl, published, name, url):
    ok, c = staged(sl, feature("a" * 12, published))
    assert ok and (c["license"], c["license_norm"]) == (published, name) and url in c["license_url"]


@pytest.mark.parametrize("published", ["CC-BY-NC-4.0", "proprietary", None])
def test_other_licences_are_neither_sampled_nor_staged(sl, monkeypatch, published):
    f = feature("b" * 12, published)
    assert staged(sl, f) == (False, None)
    monkeypatch.setattr(sl, "city_frames", lambda lat, lon: ([f, feature("c" * 12, "etalab-2.0")], {}))
    assert [x["id"] for x in sl.pmx_frames([("Town", 1, 2)], 10)] == ["c" * 12]


def test_licence_is_read_from_the_link_when_the_property_is_missing(sl):
    ok, c = staged(sl, feature("d" * 12, link="License for this object (etalab-2.0)"))
    assert ok and c["license_norm"] == "Licence Ouverte 2.0"


def test_kartaview_is_still_cc_by_sa(sl, monkeypatch):
    monkeypatch.setattr(sl, "kv_user", lambda seq: ("u", "FR", "1"))
    fr = {"src": "kartaview", "id": "9", "key": "k9", "seq": "1", "rank": 1, "lat": 1.0, "lon": 2.0, "pano": False,
          "city": "Town", "hd_url": "https://k.example/hd", "raw": {}}
    assert sl.stage("fr", fr, Image.new("RGB", (1200, 900)), "crop", 5.0, ["RUE A"])
    assert json.load(open(os.path.join(sl.STAGE, "fr", "k9.cand.json")))["license_norm"] == "CC BY-SA 4.0"


def test_assemble_corrects_pictures_staged_with_the_old_label(sl, project, monkeypatch):
    bs = project.load("build_set")
    monkeypatch.setattr(bs, "load_regions", lambda: []); monkeypatch.setattr(bs, "geo_mismatch", lambda iso, c: False)
    for pid, published in (("e" * 12, "etalab-2.0"), ("f" * 12, "CC-BY-SA-4.0"), ("9" * 12, "CC-BY-SA-4.0")):
        _, c = staged(sl, feature(pid, published, link="License for this object"))
        c.update(license_norm="CC BY-SA 4.0", license_url="https://creativecommons.org/licenses/by-sa/4.0/")
        if pid[0] == "9": c["license"] = "CC-BY-NC-4.0"
        json.dump(c, open(os.path.join(sl.STAGE, "fr", c["key"] + ".cand.json"), "w"))
    json.dump([], open(os.path.join(bs.RANKED, "FR.json"), "w")); bs.assemble()
    recs = {r["source_url"][-12:]: r for r in map(json.loads, open(os.path.join(bs.OUT, "manifest.jsonl")))}
    assert set(recs) == {"e" * 12, "f" * 12}                      # the third one's licence is not on the list
    r = recs["e" * 12]
    assert r["license"] == "Licence Ouverte 2.0" and "etalab" in r["license_url"]
    side = json.load(open(os.path.join(bs.OUT, r["file"] + ".source.json")))
    assert side["license_as_published"] == "etalab-2.0" and side["license_url_as_published"] == "https://p.example/licence"
    assert ", Licence Ouverte 2.0, via Panoramax" in r["attribution"] and r["license_url"] in r["attribution"]
    assert recs["f" * 12]["license"] == "CC BY-SA 4.0"


def test_old_sidecar_with_a_link_title_is_understood(project):
    f = project.load("licences").panoramax_licence
    assert f("License for this object (CC-BY-SA-4.0)")[0] == "CC BY-SA 4.0" and f("License for this object (CC-BY-NC-4.0)") is None


def test_probe_does_not_save_a_failed_country(sl, monkeypatch):
    class Down: status_code = 500
    monkeypatch.setattr(sl, "http_get", lambda *a, **k: Down)
    for run, name in ((sl.probe, "probe.json"), (sl.probe_kv, "probe_kv.json")):
        run({"FR"}); p = os.path.join(sl.WORK, name)
        assert not os.path.exists(p) or "FR" not in json.load(open(p))
    json.dump({"FR": [{"city": "Paris", "error": "x"}]}, open(os.path.join(sl.WORK, "probe.json"), "w"))   # saved by the old version
    monkeypatch.setattr(sl, "city_frames", lambda lat, lon, strict: ([], {})); sl.probe({"FR"})
    assert "error" not in json.load(open(os.path.join(sl.WORK, "probe.json")))["FR"][0]
