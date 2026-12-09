#!/usr/bin/env python3
"""Gate SMB using the latest nutrition balance and the current calculation COB."""

import calendar
import datetime
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time

from oref0_smb_deficit_fleet import effective


CACHE = "monitor/smb-deficit.json"
DEVICE = "openaps-nutrition-energy"
MAX_AGE = 3 * 60 * 60
MAX_RESPONSE = 512 * 1024


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_json(path):
    with open(path) as source:
        return json.load(source)


def destination():
    host = os.environ.get("NIGHTSCOUT_HOST", "").rstrip("/")
    if not host.startswith("https://"):
        raise ValueError("Nightscout HTTPS is required")
    return hashlib.sha256(host.encode()).hexdigest()


def publication_time(value):
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?Z", value)
    if match is None:
        raise ValueError("Invalid publication timestamp")
    stamp = datetime.datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S")
    fraction = float("0." + (match.group(2) or "0"))
    return calendar.timegm(stamp.utctimetuple()) + fraction


def current(sample, scope, now):
    stamp = sample["published"]
    zone = sample["zone"]
    if (sample["destination"] != scope or not finite(stamp)
            or not 0 <= now - stamp < MAX_AGE or not finite(sample["balance"])
            or not re.fullmatch(r"[A-Za-z0-9_+\-/]+", zone)
            or not os.path.isfile(os.path.join("/usr/share/zoneinfo", zone.lstrip("/")))
            or zone.startswith("/")):
        return False
    os.environ["TZ"] = zone
    time.tzset()
    return time.strftime("%Y-%m-%d", time.localtime(stamp)) == sample["day"]


def read_observation(row, scope):
    payload = row["openaps_nutrition_energy"]
    if (row["device"] != DEVICE or payload["schema"] != "openaps.nutrition-energy-day.v1"
            or payload["isPartialDay"] is not True):
        return None
    published = publication_time(row["created_at"])
    balance = payload.get("estimatedBalanceKcal")
    if payload.get("beforeFirstMeal") is True:
        rolling = payload["rolling24Balance"]
        observed = rolling["observedAt"]
        if (rolling["intakeSource"] not in ("healthKit", "nightscoutEstimated")
                or not finite(observed) or not 0 <= published - observed / 1000 < MAX_AGE):
            return None
        published = observed / 1000
        balance = rolling["balanceKcal"]
    return {
        "destination": scope,
        "published": published,
        "day": payload["day"],
        "zone": payload["timeZone"],
        "balance": balance,
    }


def refresh(scope, now):
    response = sys.stdin.buffer.read(MAX_RESPONSE + 1)
    if len(response) > MAX_RESPONSE:
        return
    rows = json.loads(response.decode("utf-8"))
    if not isinstance(rows, list) or len(rows) > 5:
        return
    latest = None
    for row in rows:
        try:
            sample = read_observation(row, scope)
            if sample and current(sample, scope, now) and (
                    latest is None or sample["published"] > latest["published"]):
                latest = sample
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if latest is None:
        return
    try:
        previous = read_json(CACHE)
        if current(previous, scope, now) and previous["published"] >= latest["published"]:
            return
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass

    with tempfile.NamedTemporaryFile(mode="w", dir="monitor", prefix=".smb-deficit-",
                                     delete=False) as staged:
        try:
            json.dump(latest, staged, allow_nan=False)
            staged.close()
            os.replace(staged.name, CACHE)
        finally:
            if os.path.exists(staged.name):
                os.unlink(staged.name)


def policy():
    prefs = read_json("preferences.json")
    managed = effective(prefs)
    if managed is not None:
        return managed
    threshold = prefs.get("smbDeficitThresholdKcal", 500)
    if not finite(threshold) or threshold < 0:
        threshold = 500
    return prefs.get("smbDeficitGateEnabled") is not False, threshold


def calculation_cob(source):
    path, field = {
        "meal": ("monitor/meal.json", "mealCOB"),
        "suggestion": ("enact/smb-suggested.json", "COB"),
    }[source]
    try:
        value = read_json(path).get(field)
        return value if finite(value) and value >= 0 else None
    except (OSError, AttributeError, ValueError, OverflowError):
        return None


def status(now, cob_source=None):
    enabled, threshold = policy()
    if not enabled:
        return "disabled"
    sample = read_json(CACHE)
    if not current(sample, destination(), now):
        return "unavailable"
    cob = calculation_cob(cob_source) if cob_source is not None else None
    if cob is None and cob_source == "suggestion":
        return "blocked"
    deficit = 4 * (cob if cob is not None else 0) - sample["balance"]
    return "blocked" if not finite(deficit) or deficit > threshold else "below-or-at-threshold"


if __name__ == "__main__":
    command = sys.argv[1]
    try:
        if command == "refresh":
            refresh(destination(), time.time())
        elif command == "status":
            print(status(time.time(), sys.argv[2] if len(sys.argv) > 2 else None))
        elif command == "enabled":
            print("yes" if policy()[0] else "no")
    except (OSError, AttributeError, KeyError, TypeError, ValueError, OverflowError):
        if command == "status":
            print("unavailable")
