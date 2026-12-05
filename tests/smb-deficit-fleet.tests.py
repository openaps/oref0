"""Exercise fleet policy reception and gating without Nightscout or a pump."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


bin_path = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(bin_path))
import oref0_smb_deficit_fleet as fleet


def openssl(*arguments, **options):
    return subprocess.run(["openssl"] + list(arguments), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True, **options).stdout


def setup_editor(name):
    private_key = name + ".pem"
    Path(private_key).write_bytes(openssl("ecparam", "-name", "prime256v1", "-genkey"))
    der = openssl("pkey", "-in", private_key, "-pubout", "-outform", "DER")
    return private_key, der


with tempfile.TemporaryDirectory() as directory:
    os.chdir(directory)
    Path("settings").mkdir()
    Path("monitor").mkdir()
    destination = "https://fixture.example"
    os.environ["NIGHTSCOUT_HOST"] = destination
    pump = "123456"
    patient = "synthetic-patient"
    preferences = Path("preferences.json")
    preferences.write_text(json.dumps({"pump_serial": pump}))
    private_key, public_key = setup_editor("authorized")
    unauthorized_key, _ = setup_editor("unauthorized")
    trust = Path(fleet.TRUST)
    trust.write_text(json.dumps({
        "destination": hashlib.sha256(destination.encode()).hexdigest(),
        "patient_id": patient,
        "pump_identity": pump,
        "editor_keys": [base64.b64encode(public_key).decode()],
        "await_first_policy": True
    }))
    trust.chmod(0o600)

    def receiver(command=None, rows=None, environment=None):
        args = [sys.executable, str(bin_path / "oref0_smb_deficit_fleet.py")]
        if command:
            args.append(command)
        return subprocess.run(args, input=json.dumps(rows).encode(), stdout=subprocess.PIPE,
                              env=environment, check=True).stdout.decode().strip()

    def gate_status(environment=None):
        return subprocess.check_output([sys.executable, str(bin_path / "oref0-smb-deficit.py"), "status"],
                                       env=environment).decode().strip()

    def refresh_through_ns_loop(rows):
        lookup = Path("response.json")
        lookup.write_text(json.dumps(rows))
        script = bin_path / "oref0-ns-loop.sh"
        refresh = re.search(r"^function refresh_smb_deficit \{.*?^\}", script.read_text(),
                            re.M | re.S).group()
        stubs = '''
        timeout() { shift; "$@"; }
        ns-get() {
            case "$3" in
                *openaps-smb-deficit-settings*"$TEST_SCOPE"*) cat response.json ;;
                *openaps-nutrition-energy*) echo '[]' ;;
                *) return 1 ;;
            esac
        }
        '''
        return subprocess.check_output(["bash", "-c", stubs + refresh + "\nrefresh_smb_deficit",
                                        str(script)], env=dict(os.environ, TEST_SCOPE=scope)).decode().strip()

    def revision(enabled, threshold, issued_offset, scope_override=None, key=private_key):
        record = {
            "scope": scope_override or scope,
            "editor": hashlib.sha256(b"ecdsa-p256-sha256\0" + public_key).hexdigest(),
            "revision": os.urandom(16).hex(),
            "issued_ms": issued_ms + issued_offset,
            "enabled": enabled,
            "threshold_millikcal": threshold,
        }
        signature = openssl("dgst", "-sha256", "-sign", key, input=fleet.message(record))
        record["signature"] = base64.b64encode(signature).decode()
        return {"device": fleet.DEVICE + "-" + scope, "openaps_smb_deficit_settings": record}

    scope = receiver("scope")
    assert len(scope) == 64
    issued_ms = int(time.time() * 1000) - 1000
    assert gate_status() == "disabled"
    original = revision(False, 500000, 10)
    assert refresh_through_ns_loop([original])
    assert gate_status() == "disabled"
    assert not receiver(rows=[revision(True, 0, 20, key=unauthorized_key)])
    assert not receiver(rows=[revision(True, 0, 30, scope_override="e" * 64)])
    assert not receiver(rows=[revision(True, 0, 90000)])
    assert not receiver(rows=[revision(True, 0, -300)])
    assert not receiver(rows=[])
    assert gate_status() == "disabled"
    sample = {
        "destination": hashlib.sha256(destination.encode()).hexdigest(),
        "published": time.time(),
        "day": time.strftime("%Y-%m-%d", time.gmtime()),
        "zone": "Etc/UTC",
        "balance": -600,
    }
    Path("monitor/smb-deficit.json").write_text(json.dumps(sample))
    assert refresh_through_ns_loop([revision(True, 600000, 40)])
    assert gate_status() == "below-or-at-threshold"
    assert receiver(rows=[revision(True, 599999, 50)])
    assert gate_status() == "blocked"
    assert not receiver(rows=[original]) and gate_status() == "blocked"
    other = dict(os.environ, NIGHTSCOUT_HOST="https://different.example")
    assert not receiver("scope", environment=other) and gate_status(other) == "unavailable"
    assert Path(fleet.CACHE).stat().st_mode & 0o777 == 0o600
    print("PASS: fleet enable and independent threshold, strict cutoff, scope, signature, replay and outage retention")
