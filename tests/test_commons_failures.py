"""An error from Commons or Openverse is not a result: it is not cached, not taken for "nothing found", and
the country or category it belonged to is asked for again on the next run."""
import json, os, sys
import pytest

ERROR = {"error": {"code": "readonly", "info": "The wiki is read-only"}}
# Texts of CirrusSearch's deepcat warnings. A failed lookup returns the files of the top category; a category with
# too many subcategories always gets this answer.
FAILED = {"search": {"warnings": "Deep category search SPARQL query failed"}}
TIMEOUT = {"search": {"warnings": "Deep category search timed out. Most likely the category has too many subcategories"}}
TOO_MANY = {"search": {"warnings": "Deep category query returned too many categories. Only a subset of categories has been applied."}}
EMPTY = {"batchcomplete": True}
DEEPCAT = dict(EMPTY, warnings=FAILED)


def pages(*ids):
    return {"query": {"pages": [{"pageid": i, "title": f"File:S{i}.jpg", "imageinfo": [{"mime": "image/jpeg", "url": f"u{i}"}]} for i in ids]}}


class Reply:
    def __init__(self, body, status=200): self.body, self.status_code, self.headers = body, status, {}
    def json(self):
        if self.body is None: raise ValueError("not JSON")
        return self.body


@pytest.fixture
def commons(project, monkeypatch):
    """commons.reply(params) decides each answer; commons.run(script, *args) runs a stage as from the shell."""
    wm = project.load("wm"); monkeypatch.setattr(wm.time, "sleep", lambda s: None)
    class Commons:
        api, failure_type, root, asked = staticmethod(wm.api), wm.ApiFailure, project.root, []
        reply = staticmethod(lambda params: EMPTY)
        @staticmethod
        def run(script, *args):
            monkeypatch.setattr(sys, "argv", [script, *args]); sys.modules.pop(script, None)
            return project.load(script)
        @staticmethod
        def candidates(name="AO.json"):
            return {c["id"] for c in json.load(open(project.root / "cache" / "candidates" / name)) if not c.get("placeholder")}
    def get(url, params=None, timeout=None):
        Commons.asked.append(params); r = Commons.reply(params)
        return r if isinstance(r, Reply) else Reply(r)
    monkeypatch.setattr(wm.S, "get", get)
    os.makedirs(project.root / "cache", exist_ok=True)
    json.dump({"AO": {"shop_signs": {"cat": "Category:Shop signs in Angola"}}}, open(project.root / "cache" / "categories.json", "w"))
    return Commons


@pytest.mark.parametrize("bad", [ERROR, DEEPCAT, dict(pages(1), warnings=TIMEOUT), Reply(None), Reply({}, 503)])
def test_failed_reply_is_raised_and_not_cached(commons, bad):
    commons.reply = lambda p: bad
    with pytest.raises(commons.failure_type): commons.api({"q": "1"})
    assert os.listdir(commons.root / "cache" / "api") == []
    commons.reply = lambda p: pages(1)
    assert commons.api({"q": "1"}) == pages(1)


def test_passing_error_is_retried(commons):
    replies = [ERROR, pages(1)]; commons.reply = lambda p: replies.pop(0)
    assert commons.api({"q": "1"}) == pages(1)


def test_error_cached_by_an_older_version_is_asked_again(commons):
    commons.reply = lambda p: pages(1); commons.api({"q": "1"})
    (f,) = os.listdir(commons.root / "cache" / "api"); json.dump(ERROR, open(commons.root / "cache" / "api" / f, "w"))
    assert commons.api({"q": "1"}) == pages(1)


@pytest.mark.parametrize("good", [EMPTY, dict(pages(1), warnings=TOO_MANY), dict(EMPTY, warnings=TOO_MANY)])
def test_true_results_are_cached(commons, good):
    commons.reply = lambda p: good
    assert commons.api({"q": "1"}) == commons.api({"q": "1"}) == good and len(commons.asked) == 1


@pytest.mark.parametrize("bad", [ERROR, DEEPCAT, Reply({}, 503)])
def test_country_with_a_failed_query_is_completed_by_the_next_run(commons, bad):
    commons.reply = lambda p: bad if "deepcat" in p["gsrsearch"] else pages(7)
    with pytest.raises(SystemExit, match="AO"): commons.run("search_commons", "AO")
    assert commons.candidates() == {7}
    commons.reply = lambda p: pages(1, 2) if "deepcat" in p["gsrsearch"] else pages(7)
    commons.asked.clear(); commons.run("search_commons", "AO")
    assert commons.candidates() == {1, 2, 7} and len(commons.asked) == 1            # only the failed query


def test_failed_query_does_not_shrink_an_existing_list(commons):
    commons.reply = lambda p: pages(1, 2); commons.run("search_commons", "AO")
    for f in os.listdir(commons.root / "cache" / "api"): os.remove(commons.root / "cache" / "api" / f)
    commons.reply = lambda p: ERROR
    with pytest.raises(SystemExit): commons.run("search_commons", "AO")
    assert commons.candidates() == {1, 2}


def test_failed_category_batch_stops_the_stage_and_keeps_the_old_list(commons):
    path = commons.root / "cache" / "categories.json"; before = path.read_text(); commons.reply = lambda p: ERROR
    with pytest.raises(commons.failure_type): commons.run("find_categories")
    assert path.read_text() == before


def test_local_search_asks_a_failed_query_again(commons, monkeypatch, project):
    lt = project.load("local_terms"); monkeypatch.setattr(lt, "LOCAL", {"AO": ("Angola", "rua", "loja", "placa")})
    monkeypatch.setenv("WHICH", "commons"); out = commons.root / "cache" / "candidates"; out.mkdir(parents=True)
    json.dump([{"id": "__q__local:rua Angola filetype:bitmap", "found_by": "local:rua Angola filetype:bitmap", "placeholder": True}],
              open(out / "AO.local.json", "w"))                                     # noted as done by the old version
    commons.reply = lambda p: ERROR if "loja" in p["gsrsearch"] else pages(3)
    commons.run("search_local")
    commons.reply = lambda p: pages(4) if "loja" in p["gsrsearch"] else pages(3)
    commons.run("search_local")
    assert commons.candidates("AO.local.json") == {3, 4}


def test_openverse_failure_is_not_noted_as_an_empty_result(commons, monkeypatch, project):
    lt = project.load("local_terms"); monkeypatch.setattr(lt, "LOCAL", {})
    monkeypatch.setenv("WHICH", "commons"); sl = commons.run("search_local")
    monkeypatch.setattr(sl.S, "get", lambda *a, **k: Reply({}, 502))
    with pytest.raises(commons.failure_type): sl.openverse("rua Angola")


def test_files_of_a_failed_lookup_are_used_but_the_query_is_asked_again(commons):
    commons.reply = lambda p: dict(pages(1), warnings=TIMEOUT) if "deepcat" in p["gsrsearch"] else pages(7)
    with pytest.raises(SystemExit): commons.run("search_commons", "AO")
    assert commons.candidates() == {1, 7}
    commons.reply = lambda p: pages(1, 2); commons.asked.clear(); commons.run("search_commons", "AO")
    assert commons.candidates() == {1, 2, 7} and len(commons.asked) == 1


def test_run_stops_when_nothing_is_answered(commons):
    commons.reply = lambda p: Reply({}, 503)
    with pytest.raises(RuntimeError, match="5 queries in a row"): commons.run("search_commons")
    assert len(commons.asked) == 5 * 12 + 1                                          # and one simple query to be sure


def test_lasting_bad_queries_do_not_stop_a_run_while_commons_answers(commons):
    """Answers from the cache do not show that Commons is up, so bad queries look as if they came in a row."""
    commons.reply = lambda p: {"query": {"general": {}}} if p.get("meta") == "siteinfo" else ERROR
    for q in range(12):
        with pytest.raises(commons.failure_type): commons.api({"q": q})


def test_failed_lookups_alone_do_not_stop_the_run(commons):
    commons.reply = lambda p: dict(pages(1), warnings=TIMEOUT)
    for q in range(8):
        with pytest.raises(commons.failure_type): commons.api({"q": q})
