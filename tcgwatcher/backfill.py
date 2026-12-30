"""One-off: price history for a game added later, from tcgcsv's daily archives (since 2024-02-08; immutable, ~3 MB each).
Their rules: download an archive once, never as a daily routine. So a day that already has a price file is skipped, and this only
runs by hand (probe workflow, input `backfill`). `python -m tcgwatcher backfill --category 81 --since 2026-03-20`"""
import datetime as dt
import json
import logging
import subprocess
import tempfile
import time
from pathlib import Path
from . import store

log = logging.getLogger("tcgwatcher.backfill")
URL = "https://tcgcsv.com/archive/tcgplayer/prices-{day}.ppmd.7z"


def days_wanted(since, today, daily=35):
    """Every day of the last `daily` days, one a week before that."""
    out, d = [], today - dt.timedelta(days=1)
    while d >= since:
        out.append(d.isoformat())
        d -= dt.timedelta(days=1 if (today - d).days < daily else 7)
    return out


def rows_from(folder, category, groups):
    rows = []
    for g in groups:
        f = Path(folder) / str(category) / str(g) / "prices"
        if f.exists():
            rows += [dict(r, groupId=g) for r in json.loads(f.read_text()).get("results", [])]
    return rows


def run(category, since, session=None):
    import requests
    from . import USER_AGENT
    s = session or requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    groups = [g["groupId"] for g in store.read_json(store.groups_path(category), {"results": []})["results"]]
    done = 0
    for day in days_wanted(dt.date.fromisoformat(since), dt.datetime.now(dt.timezone.utc).date()):
        if store.prices_path(category, day).exists():
            continue
        r = s.get(URL.format(day=day), timeout=120)
        time.sleep(6)
        if r.status_code == 429:                   # throttled: stop, do not keep knocking (28 archives in a row was the limit, 2026-12-30)
            log.warning("%s: throttled, stopping", day)
            break
        if r.status_code != 200:
            log.warning("%s: http %s", day, r.status_code)
            continue
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / "a.7z"
            arc.write_bytes(r.content)
            x = subprocess.run(["7z", "x", "-y", f"-o{tmp}", str(arc)] + [f"{day}/{category}/{g}/prices" for g in groups], capture_output=True, text=True)
            rows = rows_from(Path(tmp) / day, category, groups)
            if not rows:
                log.warning("%s: no rows (7z exit %s)", day, x.returncode)
                continue
        store.write_json(store.prices_path(category, day), {"category": category, "day": day, "source_last_updated": day, "backfilled": True, "fetched_at": day + "T20:00:00Z", "results": rows})
        done += 1
    log.info("backfill %s: %d days", category, done)
    return done
