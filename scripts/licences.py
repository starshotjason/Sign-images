"""Licences a Panoramax picture may carry to enter the set. Instances choose their own (OpenStreetMap France:
CC BY-SA 4.0, IGN: etalab-2.0), so the picture's licence is read from its metadata; one not listed here is skipped."""
import re

PANORAMAX = {  # SPDX id as published, lower case: (name used in the set, licence text)
    "cc-by-sa-4.0": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    "cc-by-4.0": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
    "cc0-1.0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "etalab-2.0": ("Licence Ouverte 2.0", "https://github.com/etalab/licence-ouverte/blob/master/LO.md"),
}


def panoramax_licence(published):
    """(name, url) for the licence a picture was published with, or None when it is not on the list. Accepts the
    bare id and the title of a licence link, 'License for this object (etalab-2.0)'."""
    text = (published or "").strip().lower(); m = re.search(r"\(([^()]+)\)$", text)
    return PANORAMAX.get(m.group(1) if m else text)
