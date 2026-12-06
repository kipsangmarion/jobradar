"""Check every board in sources.yaml and print how many jobs each returns.

    python -m pipeline.check_boards
"""
from pathlib import Path

import httpx
import yaml

from .sources import ENDPOINTS, PARSERS, UA

cfg = yaml.safe_load((Path(__file__).parent / "sources.yaml").read_text())
with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as c:
    for ats, boards in cfg["boards"].items():
        for b in boards:
            url = ENDPOINTS[ats].format(board=b["board"])
            try:
                r = c.get(url)
                n = len(PARSERS[ats](r.json(), b["name"])) if r.status_code == 200 else 0
                print(f"{'OK ' if r.status_code == 200 else 'BAD'} {ats:10} {b['board']:20} {r.status_code} {n} jobs")
            except Exception as e:  # noqa: BLE001
                print(f"ERR {ats:10} {b['board']:20} {e}")
