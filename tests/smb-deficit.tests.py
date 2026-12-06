import datetime
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile


staged = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(staged))
helper = staged / "oref0-smb-deficit.py"
text = (staged / "oref0-pump-loop.sh").read_text()
functions = "\n".join(re.search(r"^function " + name + r" \{.*?^\}", text,
                                re.M | re.S).group() for name in
                      ("smb_deficit_blocks", "determine_basal", "smb_bolus"))
env = dict(os.environ, NIGHTSCOUT_HOST="https://fixture.example", HELPER=str(helper))
now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def observation(balance, age=10, stamp=None, partial=True):
    stamp = stamp or now - datetime.timedelta(seconds=age)
    return {"device": "openaps-nutrition-energy", "created_at": stamp.isoformat() + "Z",
            "openaps_nutrition_energy": {"schema": "openaps.nutrition-energy-day.v1",
                "isPartialDay": partial, "day": stamp.date().isoformat(), "timeZone": "Etc/UTC",
                "estimatedBalanceKcal": balance}}


with tempfile.TemporaryDirectory() as name:
    os.chdir(name)
    for directory in ("monitor", "enact", "settings"):
        Path(directory).mkdir()
    prefs = Path("preferences.json")
    prefs.write_text("{}")
    cache = Path("monitor/smb-deficit.json")
    model = Path("settings/model.json")
    model.write_text('"522"')

    def run_helper(command, rows=None, settings=None, cob_source=None):
        args = [sys.executable, str(helper), command]
        if cob_source is not None:
            args.append(cob_source)
        return subprocess.run(args,
            env=settings or env, input=json.dumps(rows).encode() if rows else b"",
            stdout=subprocess.PIPE, check=True).stdout.decode().strip()

    def set_balance(balance):
        if cache.exists():
            cache.unlink()
        run_helper("refresh", [observation(balance)])

    def run_pump(command, late=False):
        harness = '''exec 3>/dev/null 4>/dev/null
        smb_deficit_helper="$HELPER"
        update_glucose_noise() { :; }
        refresh_meal_from_pump_clock() { :; }
        try_return() { "$@"; }
        file_is_recent() { :; }
        nonl() { cat; }
        cp() { shift; command cp "$@"; }
        oref0-determine-basal() {
            printf '%s\n' "$@" > args
            echo '{"duration":30,"rate":1}'
        }
        mdt() {
            echo "$1" >> radio
            if [ "${LATE:-0}" = 1 ] && [ "$#" = 7 ]; then
                echo '{"smbDeficitThresholdKcal":100}' > preferences.json
            fi
        }
        '''
        return subprocess.run(["bash", "-c", harness + "\n" + functions + "\n" + command],
            env=dict(env, LATE=str(int(late))), stdout=subprocess.PIPE,
            check=True).stdout.decode()

    assert run_helper("status") == "unavailable"
    set_balance(-501)
    assert run_helper("status") == "blocked"
    assert "temp basal only" in run_pump("determine_basal")
    assert "--microbolus" not in Path("args").read_text()
    assert json.loads(Path("enact/smb-suggested.json").read_text())["duration"] == 30
    Path("enact/smb-suggested.json").write_text('{"units":0.1,"COB":0}')
    assert "withheld" in run_pump("smb_bolus")
    assert not Path("radio").exists()
    run_helper("refresh", [observation(-10, 15)])
    assert run_helper("status") == "blocked"
    assert run_helper("status", settings=dict(env, NIGHTSCOUT_HOST="https://other.example")) == "unavailable"
    prefs.write_text('{"smbDeficitGateEnabled":false,"smbDeficitThresholdKcal":0}')
    assert run_helper("status") == "disabled"
    run_pump("determine_basal")
    assert "--microbolus" in Path("args").read_text()
    prefs.write_text("{}")
    set_balance(-500)
    assert run_helper("status") == "below-or-at-threshold"
    run_pump("determine_basal")
    assert "--microbolus" in Path("args").read_text()
    Path("enact/smb-suggested.json").write_text('{"units":0.1,"COB":0}')
    assert "withheld" in run_pump("smb_bolus", late=True)
    assert Path("radio").read_text().splitlines() == ["-f", "-f"]
    assert not Path("enact/bolused.json").exists()
    prefs.write_text("{}")
    set_balance(-280)
    meal = Path("monitor/meal.json")
    suggestion = Path("enact/smb-suggested.json")
    for cob, expected in ((50, "below-or-at-threshold"),
                          (55, "below-or-at-threshold"), (55.01, "blocked")):
        meal.write_text(json.dumps({"mealCOB": cob}))
        suggestion.write_text(json.dumps({"units": 0.1, "COB": cob}))
        assert run_helper("status", cob_source="meal") == expected
        assert run_helper("status", cob_source="suggestion") == expected
    meal.write_text('{"mealCOB":50}')
    suggestion.write_text('{"units":0.1,"COB":60}')
    assert run_helper("status", cob_source="meal") == "below-or-at-threshold"
    assert "withheld" in run_pump("smb_bolus")
    for invalid in ({}, {"COB": True}, {"COB": -1}):
        suggestion.write_text(json.dumps({"units": 0.1, **invalid}))
        assert "withheld" in run_pump("smb_bolus")
    assert Path("radio").read_text().splitlines() == ["-f", "-f"]
    meal.unlink()
    model.write_text('"512"')
    prefs.write_text('{"smbDeficitGateEnabled":false}')
    run_pump("determine_basal")
    assert "--microbolus" not in Path("args").read_text()
    prefs.write_text("{}")
    cache.unlink()
    bad = [observation(-600, 10800), observation(-600, -300), observation(-600, partial=False)]
    bad.append(observation(-600, stamp=now - datetime.timedelta(days=1)))
    run_helper("refresh", bad)
    assert run_helper("status") == "unavailable"
    assert not cache.exists()
    rolling = observation(-10)
    rolling_data = rolling["openaps_nutrition_energy"]
    del rolling_data["estimatedBalanceKcal"]
    rolling_data.update(beforeFirstMeal=True, rolling24Balance={
        "observedAt": (now.replace(tzinfo=datetime.timezone.utc).timestamp() - 30) * 1000,
        "balanceKcal": -650,
        "intakeSource": "healthKit",
    })
    run_helper("refresh", [rolling])
    assert run_helper("status") == "blocked"
    run_helper("refresh", [observation(-10, age=5)])
    assert run_helper("status") == "below-or-at-threshold"
    functions = runpy.run_path(str(helper))
    published = functions["publication_time"]("2026-12-04T23:00:00Z")
    night = {"published": published, "zone": "Etc/UTC", "day": "2026-12-04",
             "balance": -700, "destination": "fixture"}
    assert functions["current"](night, "fixture", published + 7200)
    assert not functions["current"](night, "fixture", published + 10800)
    print("PASS: threshold, preferences, overnight carryover and expiry, temp-only and pre-send gate")
