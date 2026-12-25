"""Polite Wikimedia Commons API client: one request at a time, min interval, 429 backoff, disk cache."""
import hashlib, json, os, time, random
import requests

UA = "SignAddressTestset/0.1 (open-license street-sign test set builder; python-requests)"
API = "https://commons.wikimedia.org/w/api.php"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cache", "api")
os.makedirs(CACHE, exist_ok=True)
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Encoding": "gzip"})
MIN_INTERVAL = float(os.environ.get("WM_MIN_INTERVAL", "5"))
_last = [0.0]
ERROR_TRIES = 3                              # how often one query may come back as an error before api() raises

class ApiFailure(RuntimeError):
    """Commons answered, but with an error instead of a result."""

def failure(d):
    """Why a reply is not a result, or "". Commons sends errors with HTTP 200, and a search whose category
    lookup failed (deepcat) as an empty result with only a warning to tell it from a true "nothing found"."""
    if not isinstance(d, dict): return "not a JSON object"
    if "error" in d: return f"{d['error'].get('code')}: {d['error'].get('info')}"
    if "query" not in d and (d.get("warnings") or {}).get("search"): return f"search warning: {d['warnings']['search']}"
    return ""

def api(params, use_cache=True):
    """The reply to one API query. Only results are cached; an error that lasts raises ApiFailure."""
    params = dict(params, format="json", formatversion="2", maxlag="5")
    key = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()
    path = os.path.join(CACHE, key + ".json")
    if use_cache and os.path.exists(path):
        with open(path) as f:
            try: d = json.load(f)
            except ValueError: d = None
        if not failure(d): return d          # caches from before this check hold error replies: ask again
    delay, errors = 20, 0
    for attempt in range(12):
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            r = S.get(API, params=params, timeout=60)
        except requests.RequestException as e:
            print("  net error", e, flush=True); time.sleep(delay); delay = min(delay * 2, 300); continue
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("retry-after")
            w = (int(ra) if ra and ra.isdigit() else delay) + random.uniform(1, 4)
            print(f"  HTTP {r.status_code}, sleeping {w:.0f}s", flush=True)
            time.sleep(w); delay = min(delay * 2, 300); continue
        try: d = r.json()
        except ValueError: d = None
        if isinstance(d, dict) and d.get("error", {}).get("code") == "maxlag":
            time.sleep(10); continue
        why = failure(d)
        if why:
            errors += 1
            print(f"  HTTP {r.status_code}, API failure ({errors}/{ERROR_TRIES}): {why[:200]}", flush=True)
            if errors >= ERROR_TRIES: raise ApiFailure(f"{why[:200]} for {json.dumps(params)[:200]}")
            time.sleep(delay); delay = min(delay * 2, 300); continue
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, path)
        return d
    raise RuntimeError("giving up on " + json.dumps(params)[:200])
