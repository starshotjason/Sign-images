"""Polite Wikimedia Commons API client: one request at a time, min interval, 429 backoff, disk cache."""
import hashlib, json, os, re, time, random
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

MAX_DOWN = 5                                 # queries in a row without any usable answer before the run stops
_down = [0]

class ApiFailure(RuntimeError):
    """One query got no result. `reply` holds what came with a failed category lookup: true, but not everything."""
    def __init__(self, text, reply=None):
        super().__init__(text); self.reply = reply

class ApiDown(RuntimeError):
    """Query after query failed: stop the run instead of asking for hours. Not an ApiFailure, so nothing catches it."""

# When its category lookup fails, deepcat: searches the top category alone and only a warning says so. The other
# warning, "returned too many categories. Only a subset ... applied", is the lasting answer for a large country.
LOOKUP_FAILED = re.compile(r"Deep category search (SPARQL query failed|timed out)")

def failure(d):
    """Why a reply is not a full result, or "". Commons sends errors with HTTP 200."""
    if not isinstance(d, dict): return "not a JSON object"
    if "error" in d: return f"{d['error'].get('code')}: {d['error'].get('info')}"
    m = LOOKUP_FAILED.search(json.dumps((d.get("warnings") or {}).get("search") or ""))
    return m.group(0) if m else ""

def answering():
    """Does Commons answer the simplest search? Tells a few bad queries from an outage."""
    try: return "query" in S.get(API, params={"action": "query", "list": "search", "srsearch": "sign", "srlimit": "1", "format": "json"}, timeout=60).json()
    except (requests.RequestException, ValueError, TypeError): return False

def _give_up(text, reply=None):
    """Raise for a query that got no result. A failed category lookup still shows that Commons is answering."""
    _down[0] = 0 if reply else _down[0] + 1
    if _down[0] >= MAX_DOWN and answering(): _down[0] = 0      # answers from the cache do not reset the count
    if _down[0] >= MAX_DOWN: raise ApiDown(f"{MAX_DOWN} queries in a row failed, last: {text}")
    raise ApiFailure(text, reply)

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
            if errors >= ERROR_TRIES: _give_up(f"{why[:200]} for {json.dumps(params)[:200]}", d if isinstance(d, dict) and "error" not in d else None)
            time.sleep(delay); delay = min(delay * 2, 300); continue
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, path)
        _down[0] = 0
        return d
    _give_up("no usable answer for " + json.dumps(params)[:200])
