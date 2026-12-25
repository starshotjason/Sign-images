"""Flickr's robots.txt closes www.flickr.com to this crawler. Every script that uses the network runs here against a
made-up web whose search results point at Flickr pages; asking for one of those pages fails the test."""
import ast, io, json, os, re, runpy, sys
from urllib.parse import parse_qs, urlparse
import pytest, requests
from PIL import Image

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
PAGE = "https://www.flickr.com/photos/x/77"
STATIC = "https://live.staticflickr.com/1/77_aa_b.jpg"
OPENVERSE = {"results": [{"id": "0a-1b", "source": "flickr", "title": "Asmara street sign", "foreign_landing_url": PAGE, "url": STATIC,
                          "width": 3000, "height": 2000, "filetype": "jpg", "license": "by", "license_version": "2.0", "creator": "B",
                          "license_url": "https://creativecommons.org/licenses/by/2.0/", "tags": [{"name": "Asmara"}]}]}
COMMONS = {"query": {"pages": [{"pageid": 11, "title": "File:Street sign in Asmara, Eritrea.jpg", "categories": [], "imageinfo": [{
    "mime": "image/jpeg", "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sign.jpg", "width": 4000, "height": 3000, "size": 5000000,
    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Sign.jpg", "extmetadata": {
        "LicenseShortName": {"value": "CC BY 2.0"}, "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/2.0"},
        "Artist": {"value": "A"}, "Credit": {"value": f'<a href="{PAGE}">Flickr</a>'}}}]}]}}


def is_flickr_page(url):
    host = urlparse(url).hostname or ""
    return host == "flickr.com" or host.endswith(".flickr.com")

def picture():
    b = io.BytesIO(); Image.effect_noise((1920, 1440), 60).convert("RGB").save(b, "JPEG"); return b.getvalue()


@pytest.fixture
def web(project, monkeypatch):
    """Answers below requests' sessions, so redirects and every session a script makes come through here."""
    asked, jpeg = [], picture()
    def send(self, request, **kw):
        asked.append(request.url)
        if is_flickr_page(request.url): raise AssertionError(f"asked for a Flickr page: {request.url}")
        host = urlparse(request.url).hostname; r = requests.Response(); r.status_code, r.url, r.request = 200, request.url, request
        if host == "api.openverse.org": body = OPENVERSE
        elif host == "commons.wikimedia.org":
            q = parse_qs(urlparse(request.url).query)
            body = {"query": {"pages": [{"title": t, "categoryinfo": {"files": 9}} for t in q["titles"][0].split("|")]}} if "titles" in q else COMMONS
        elif host in ("api.panoramax.xyz", "api.kartaview.org"): body = {}
        elif host == "thumb.wikimedia.org": body = jpeg
        else: raise AssertionError(f"unexpected address: {request.url}")
        r._content = body if isinstance(body, bytes) else json.dumps(body).encode(); r._content_consumed = True
        return r
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr("time.sleep", lambda s: None)
    countries = project.load("countries"); countries.COUNTRIES[:] = [c for c in countries.COUNTRIES if c[0] == "ER"]
    project.asked = asked
    def run(name, *args):
        monkeypatch.setattr(sys, "argv", [name, *args]); runpy.run_path(str(project.root / "scripts" / name), run_name="__main__")
    project.run = run
    yield project
    assert not [u for u in asked if is_flickr_page(u)]        # also when a script swallowed the refusal


def collect(web):
    web.run("find_categories.py"); web.run("search_commons.py"); web.run("search_openverse.py"); web.run("search_local.py")
    web.run("build_set.py", "rank"); web.run("build_set.py", "fetch")

def streetlevel(web):
    web.run("search_streetlevel.py", "probe"); web.run("search_streetlevel.py", "probe_kv")
    web.run("search_streetlevel.py", "run")

def repair(web):
    st = web.root / "staging" / "er"; st.mkdir(parents=True)
    for key, source in (("f0a-1b", "openverse"), ("c11", "wikimedia_commons")):
        (st / f"{key}.jpg").write_bytes(b"x")
        (st / f"{key}.cand.json").write_text(json.dumps({"key": key, "source": source, "page_url": PAGE, "width": 1024, "height": 768,
                                                         "original_url": STATIC if source == "openverse" else "https://upload.wikimedia.org/wikipedia/commons/a/ab/S.jpg"}))
    web.run("repair_sidecars.py", "--root", str(web.root), "--lookup")

# What runs every script that can reach the network. A new one fails the test below until it is added here.
RUNS = {"find_categories.py": collect, "search_commons.py": collect, "search_openverse.py": collect, "search_local.py": collect,
        "build_set.py": collect, "search_streetlevel.py": streetlevel, "repair_sidecars.py": repair,
        "wm.py": collect, "search_commons_lib.py": collect}       # the last two are libraries the searches use


NETWORK = {"requests", "urllib.request", "urllib3", "http.client", "httpx", "aiohttp", "socket", "ftplib", "pycurl", "wm", "search_commons_lib"}

def imported(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import): yield from (a.name for a in n.names)
        if isinstance(n, ast.ImportFrom): yield n.module; yield from (f"{n.module}.{a.name}" for a in n.names)

def test_every_script_that_uses_the_network_is_run_here():
    text = {f: open(os.path.join(SCRIPTS, f), encoding="utf-8").read() for f in os.listdir(SCRIPTS) if f.endswith((".py", ".sh"))}
    trees = {f: ast.parse(t) for f, t in text.items() if f.endswith(".py")}
    def networked(tree): return any(name == m or name.startswith(m + ".") for name in imported(tree) for m in NETWORK)
    assert {f for f, t in trees.items() if networked(t)} == set(RUNS)
    assert not [f for f, t in text.items() if re.search(r"\b(curl|wget)\b", t)]
    assert not [f for f, t in text.items() if f not in trees and "flickr.com" in t]
    # The one mention of the site in the code is the check that recognises a Flickr candidate.
    named = [(f, n.value) for f, t in trees.items() for n in ast.walk(t)
             if isinstance(n, ast.Constant) and isinstance(n.value, str) and "flickr.com" in n.value]
    assert named == [("build_set.py", "flickr.com")]


@pytest.mark.parametrize("run", [collect, streetlevel, repair])
def test_no_script_asks_for_a_flickr_page(web, run, capsys):
    run(web); out = capsys.readouterr().out; hosts = {urlparse(u).hostname for u in web.asked}
    if run is collect:                                        # the Flickr find went all the way to fetch, and stopped there
        assert {"api.openverse.org", "commons.wikimedia.org", "thumb.wikimedia.org"} == hosts
        assert "1 new Flickr candidates left out" in out and "openverse candidates" in out and "local-language candidates" in out
        assert [p.name for p in (web.root / "staging" / "er").glob("*.cand.json")] == ["c11.cand.json"]
    if run is streetlevel: assert hosts == {"api.panoramax.xyz", "api.kartaview.org"}
    if run is repair: assert hosts == {"commons.wikimedia.org"} and "2 records lost" in out
