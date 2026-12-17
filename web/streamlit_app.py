"""The website: the bjlab UI, hosted on Streamlit Community Cloud.

Community Cloud installs ``web/requirements.txt`` and runs
``streamlit run web/streamlit_app.py`` from the repo root. bjlab itself is
not installed there: this file puts the checked-out ``src/`` on the path
instead (and on ``PYTHONPATH``, for the child processes the page starts),
so the site always runs the code it was deployed from.

The site's cache is empty after every reboot, so it starts from
``web/cache/``: the default game's charts (the deviation chart alone takes
30+ minutes to derive) and its heads-up simulations at the default seed.
``web/refresh_cache.py`` rebuilds those files.
"""

import json
import os
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent
SRC = str(WEB.parent / "src")
if SRC not in sys.path:  # Streamlit re-runs this file on every click
    sys.path.insert(0, SRC)
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [SRC, os.environ.get("PYTHONPATH")]))

from bjlab.store import JsonStore  # noqa: E402  (needs the path above)
from bjlab.ui.app import main, open_store  # noqa: E402


def seeded_store() -> JsonStore:
    """The cache, plus anything in ``web/cache/`` it is missing."""
    store = open_store()
    for path in sorted((WEB / "cache").glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if store.get(entry["key"]) is None:
            store.put(entry["key"], entry["value"])
    return store


if __name__ == "__main__":
    main(seeded_store(), hosted=True)
