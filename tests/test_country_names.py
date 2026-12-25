"""A candidate that names its own country is not marked down for naming another one."""
import pytest


@pytest.fixture
def bs(project): return project.load("build_set")


@pytest.mark.parametrize("iso, text", [
    ("PG", "shop signs in papua new guinea"), ("GQ", "signs in equatorial guinea"), ("GW", "signs in guinea-bissau"),
    ("SS", "signs in south sudan"), ("CD", "signs in the democratic republic of the congo"), ("CD", "a shop in dr congo"),
    ("CG", "signs in the republic of the congo"), ("GN", "signs in guinea"), ("SD", "signs in sudan"),
    ("CA", "street signs in toronto, ontario"), ("AU", "sydney and melbourne"), ("SG", "signs in singapore"),
    ("GB", "shop signs in northern ireland"), ("US", "signs in new mexico"), ("TW", "taiwan, republic of china"),
    ("CN", "people's republic of china"), ("IE", "signs in the republic of ireland"), ("GE", "georgia (country)"), ("PS", "the west bank"),
    ("EG", "a shop on the west bank, luxor"),
    ("CN", "shanghai, people\u2019s republic of china"), ("CN", "peoples republic of china"), ("CN", "republic of china era, shanghai"),
    ("US", "ontario, california"), ("US", "melbourne, florida"), ("US", "atlanta, georgia"), ("US", "new england"),
    ("CA", "london, ontario, canada"), ("SG", "little india, singapore"), ("CN", "inner mongolia, china"),
    ("GW", "guinea bissau"), ("PG", "new guinea"), ("NG", "niger state, nigeria"), ("CD", "democratic republic of congo")])
def test_own_name_is_not_another_country(bs, iso, text): assert not bs.other_country_named(iso, text)


@pytest.mark.parametrize("iso, text", [
    ("GN", "signs in papua new guinea"), ("GN", "signs in guinea-bissau"), ("SD", "signs in south sudan"),
    ("CG", "democratic republic of the congo"), ("PG", "papua new guinea and guinea"), ("TD", "chad smith, new york"),
    ("MX", "signs in new mexico"), ("WS", "signs in american samoa"), ("US", "signs in toronto"), ("GB", "sydney"),
    ("IE", "signs in northern ireland"), ("MY", "signs in singapore"), ("CI", "signs in ghana"), ("IN", "little india"),
    ("GE", "atlanta, georgia"), ("MN", "inner mongolia"), ("NE", "niger state"), ("TD", "chad, toronto"), ("US", "shop signs in georgia (country)")])
def test_another_country_is_still_noticed(bs, iso, text): assert bs.other_country_named(iso, text)


def candidate(bs, iso, title, found_by="keyword"):
    name, langs, script = next((c[1], c[5], c[3]) for c in bs.COUNTRIES if c[0] == iso)
    c = {"source": "wikimedia_commons", "title": title, "categories": [], "description": "", "found_by": found_by,
         "width": 4000, "height": 3000, "bytes": 1, "mime": "image/jpeg", "_iso": iso, "_country": name}
    return bs.score(c, langs, script)[0]


@pytest.mark.parametrize("iso, name", [("PG", "Papua New Guinea"), ("GQ", "Equatorial Guinea"), ("GW", "Guinea-Bissau"),
                                       ("SS", "South Sudan"), ("CD", "the Democratic Republic of the Congo"), ("CD", "DR Congo"),
                                       ("CI", "Côte d'Ivoire"), ("SZ", "Swaziland"), ("CI", "Cote d\u2019Ivoire"),
                                       ("CD", "Democratic Republic of Congo"), ("GW", "Guinea Bissau")])
def test_keyword_candidate_naming_its_country_is_not_marked_down(bs, iso, name):
    assert candidate(bs, iso, f"Shop sign in {name}") >= candidate(bs, "KE", "Shop sign in Kenya") >= 0


def test_keyword_candidate_that_does_not_name_its_country_is_marked_down(bs):
    assert candidate(bs, "CD", "Shop sign") == candidate(bs, "CD", "Shop sign in DR Congo") - 8
