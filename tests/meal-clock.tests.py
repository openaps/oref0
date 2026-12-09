import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

bin_path = Path(sys.argv[1]).resolve()
source = (bin_path / "oref0-pump-loop.sh").read_text()
ns_source = (bin_path / "oref0-ns-loop.sh").read_text()
assert "monitor/meal.json" not in re.search(
    r"^function ns_meal_carbs \{.*?^\}", ns_source, re.M | re.S
).group()
names = ("refresh_pumphistory_and_reservoir", "invoke_pumphistory_etc",
         "meal_pump_clock_is_current", "refresh_meal_from_pump_clock", "check_cp_meal", "determine_basal")
body = "\n".join(re.search(r"^function " + name + r" \{.*?^\}", source, re.M | re.S).group()
                 for name in names)
harness = r"""
exec 3>/dev/null 4>/dev/null
try_return() { "$@"; }
retry_return() { "$@"; }
check_status() { echo status >> captured; }
read_pumphistory() { echo history >> captured; }
check_tempbasal() { echo temp-basal >> captured; }
invoke_reservoir_etc() { echo reservoir >> captured; }
check_clock() { echo clock >> captured; }
stat() { cat fixture-captured; }
date() {
    if [ "$1" = "-d" ]; then
        printf '%s\n' "$PUMP_EPOCH"
    else
        cat fixture-now
    fi
}
run_remote_command() {
    echo meal >> captured
    if [ "$MEAL_MODE" = expire ]; then echo 1060 > fixture-now; fi
    if [ "$MEAL_MODE" = failure ]; then return 1; fi
    echo '{"carbs":10,"mealCOB":4}'
}
update_glucose_noise() { :; }
smb_deficit_blocks() {
    grep -q '"mealCOB":4' monitor/meal.json || exit 75
    echo gate >> captured
    return 1
}
oref0-determine-basal() {
    echo controller >> captured
    echo '{"rate":0}'
}
cp() { shift; command cp "$@"; }
"""
cases = [
    ("valid", 1000, 999, 976, "2026-01-01T00:00:00-08:00", "ok", 0, "meal gate controller"),
    ("expired", 1000, 940, 963, "2026-01-01T00:00:00Z", "ok", 1, ""),
    ("future capture", 1000, 1001, 1000, "2026-01-01T00:00:00Z", "ok", 1, ""),
    ("pump clock lag", 1000, 999, 910, "2026-01-01T00:00:00Z", "ok", 1, ""),
    ("pump clock lead", 1000, 999, 1090, "2026-01-01T00:00:00Z", "ok", 1, ""),
    ("malformed clock", 1000, 999, 999, "2026-01-01T00:00:00", "ok", 1, ""),
    ("missing reading", 1000, 999, 1000, None, "ok", 1, ""),
    ("expires during calculation", 1000, 1000, 1000, "2026-01-01T00:00:00Z", "expire", 1, "meal"),
    ("meal calculation error", 1000, 1000, 1000, "2026-01-01T00:00:00Z", "failure", 1, "meal"),
]
for label, now, captured, epoch, clock, mode, result, expected in cases:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for subdir in ("monitor", "settings", "enact"):
            (root / subdir).mkdir()
        (root / "settings/model.json").write_text('"522"')
        (root / "monitor/status.json").write_text('{"suspended":false,"bolusing":false}')
        if clock is not None:
            (root / "monitor/clock-zoned.json").write_text(json.dumps(clock))
        original = '{"carbs":100,"mealCOB":30}'
        meal = root / "monitor/meal.json"
        meal.write_text(original)
        (root / "fixture-now").write_text(str(now))
        (root / "fixture-captured").write_text(str(captured))
        events = root / "captured"
        env = dict(os.environ, MEAL_MODE=mode, PUMP_EPOCH=str(epoch))
        exe = harness + body + "\nrefresh_pumphistory_and_reservoir && determine_basal"
        p = subprocess.run(["bash", "-c", exe], cwd=str(root), env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        wanted = "status history temp-basal reservoir clock".split() + expected.split()
        assert p.returncode == result, (label, p.returncode, p.stderr.decode())
        assert events.read_text().split() == wanted, (label, events.read_text())
        if result:
            assert meal.read_text() == original, label
            assert not (root / "enact/smb-suggested.json").exists(), label
        else:
            assert json.loads(meal.read_text())["mealCOB"] == 4, label
print("PASS: 9 no-radio cases, clock after pump reads, current meal before SMB gate, stale clock blocks new suggestions")
