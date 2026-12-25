"""What a staged file is: the source's untouched original, or a rendition of it. Shared by build_set.py,
export_repo.py and repair_sidecars.py. Importing this module touches neither disk nor network."""
import collections

COMMONS_STEPS = (1920, 1280)
FLICKR_OK = {4: "CC BY 2.0", 5: "CC BY-SA 2.0", 9: "CC0 1.0", 10: "Public domain", 11: "CC BY 4.0", 12: "CC BY-SA 4.0"}
FLICKR_RENDITION = ("Flickr's published 1024 px 'large' rendition, served by the Openverse image "
                    "API (Flickr originals were throttled for this client)")
UNMODIFIED = "Unmodified original."
# `derivative` is "" only for a file known to be the original. A record that has lost the answer says this.
NOT_RECORDED = "Not recorded whether this file is the source's original or a smaller rendition of it"

# In the ATTRIBUTIONS.md heading; the second is what it said before, which was never true of the renditions.
COPIES_SENTENCE = "Each entry ends by saying whether the file is the source's unmodified original or a copy derived from it."
OLD_COPIES_SENTENCE = "Files are the source-published originals, byte-unmodified."


def commons_urls(c):
    """Commons media: upload.wikimedia.org throttles this client, but thumb.wikimedia.org (the host the
    Commons API itself returns for thumbnails) serves the standard renditions. Use the largest standard
    step >= 1000 px; fall back to the original on upload.wikimedia.org."""
    o = c["original_url"].split("?")[0]; w, h = c.get("width") or 0, c.get("height") or 0
    base = o.replace("://upload.wikimedia.org/wikipedia/commons/", "://thumb.wikimedia.org/wikipedia/commons/thumb/")
    fn = o.rsplit("/", 1)[1]
    out = []
    for step in COMMONS_STEPS:
        if w > step and max(step, step * h / max(w, 1)) >= 1000:
            out.append((f"{base}/{step}px-{fn}", f"Wikimedia Commons standard {step}px-wide rendition (thumb.wikimedia.org)"))
    out.append((o, ""))
    return out


def openverse_url(openverse_id):
    return f"https://api.openverse.org/v1/images/{openverse_id}/thumb/?full_size=true&compressed=false"


def copy_note(derivative):
    """Last sentence of a photo's attribution."""
    return derivative + "." if derivative else UNMODIFIED


def provenance_lines(recs):
    """README bullets: how many files are originals, and how many are each kind of rendition."""
    n = collections.Counter((r.get("derivative") or "original").split(" (")[0][:90] for r in recs)
    return [f"- {v}: {k}" for k, v in n.most_common()]
