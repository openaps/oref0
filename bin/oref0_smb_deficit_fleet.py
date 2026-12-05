#!/usr/bin/env python3
"""Read a signed fleet setting from Nightscout outside the pump loop."""

import base64
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time


DEVICE = "openaps-smb-deficit-settings"
SCHEMA = "openaps.smb-deficit-settings.v1"
TRUST = "settings/smb-deficit-fleet.json"
CACHE = "settings/smb-deficit-fleet-applied.json"
P256_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")
HEX_SHA256 = re.compile("[a-f0-9]{64}")
MAX_SAFE_INTEGER = 9007199254740991


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def unique_object(pairs):
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Duplicate field")
    return document


def read_private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise ValueError("Settings require a private, owner-controlled file")
        raw = source.read(16385)
    if len(raw) > 16384:
        raise ValueError("Settings file is too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)


def context(preferences):
    trust = read_private(TRUST)
    host = os.environ.get("NIGHTSCOUT_HOST", "").rstrip("/")
    if not host.startswith("https://") or trust["destination"] != sha256(host.encode("utf-8")):
        raise ValueError("Nightscout destination changed")
    patient = trust["patient_id"]
    pump = trust["pump_identity"]
    if (not patient or "\n" in patient or "\r" in patient
            or re.fullmatch("[0-9]{6}", pump) is None or preferences.get("pump_serial") != pump):
        raise ValueError("Patient or pump scope changed")
    keys = {}
    configured = trust["editor_keys"]
    if type(configured) is not list or not 1 <= len(configured) <= 8:
        raise ValueError("No trusted editors")
    for encoded in configured:
        der = base64.b64decode(encoded, validate=True)
        if len(der) != 91 or not der.startswith(P256_PREFIX):
            raise ValueError("Invalid editor key")
        keys[sha256(b"ecdsa-p256-sha256\0" + der)] = der
    bound = "\n".join([SCHEMA, trust["destination"], patient, pump]).encode("utf-8")
    return sha256(bound), keys, trust.get("await_first_policy") is True


def message(record):
    return ("\n".join([SCHEMA, record["scope"], record["editor"], record["revision"],
                       str(record["issued_ms"]), "1" if record["enabled"] else "0",
                       str(record["threshold_millikcal"])]) + "\n").encode("utf-8")


def order(record):
    return record["issued_ms"], record["editor"], record["revision"]


def valid_fields(record, scope):
    return (type(record) is dict and set(record) == {
                "scope", "editor", "revision", "issued_ms", "enabled", "threshold_millikcal", "signature"}
            and record["scope"] == scope and HEX_SHA256.fullmatch(record["editor"]) is not None
            and re.fullmatch("[0-9a-f]{32}", record["revision"]) is not None
            and type(record["issued_ms"]) is int and 0 < record["issued_ms"] <= MAX_SAFE_INTEGER
            and type(record["enabled"]) is bool and type(record["threshold_millikcal"]) is int
            and 0 <= record["threshold_millikcal"] <= MAX_SAFE_INTEGER)


def verify(record, der):
    signature = base64.b64decode(record["signature"], validate=True)
    if not 8 <= len(signature) <= 72:
        return False
    with tempfile.TemporaryDirectory(prefix="openaps-smb-fleet-") as directory:
        key_path = os.path.join(directory, "key.pem")
        signature_path = os.path.join(directory, "signature")
        with open(key_path, "wb") as key:
            key.write(b"-----BEGIN PUBLIC KEY-----\n" + base64.encodebytes(der)
                      + b"-----END PUBLIC KEY-----\n")
        with open(signature_path, "wb") as file:
            file.write(signature)
        return subprocess.run(["openssl", "dgst", "-sha256", "-verify", key_path, "-signature", signature_path],
                              input=message(record), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=2).returncode == 0


def accepted(scope):
    record = read_private(CACHE)
    if not valid_fields(record, scope):
        raise ValueError("Cached setting is from a different scope")
    return record


def effective(preferences):
    try:
        scope, _, await_first_policy = context(preferences)
        try:
            record = accepted(scope)
        except FileNotFoundError:
            return (False, 500.0) if await_first_policy else None
        return record["enabled"], record["threshold_millikcal"] / 1000.0
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None


def refresh(preferences, stream, now):
    scope, keys, _ = context(preferences)
    raw = stream.read(65537)
    if len(raw) > 65536:
        return False
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if type(rows) is not list or len(rows) > 20:
        return False
    try:
        previous = accepted(scope)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        previous = None
    candidates = []
    for row in rows:
        try:
            record = row["openaps_smb_deficit_settings"]
            if (row["device"] == DEVICE + "-" + scope and valid_fields(record, scope)
                    and record["editor"] in keys
                    and record["issued_ms"] <= int(now * 1000) + 60000
                    and (previous is None or order(record) > order(previous))):
                candidates.append(record)
        except (KeyError, TypeError, ValueError):
            continue
    for record in sorted(candidates, key=order, reverse=True)[:4]:
        try:
            if not verify(record, keys[record["editor"]]):
                continue
        except (ValueError, TypeError, subprocess.TimeoutExpired):
            continue
        settings_dir = os.path.dirname(CACHE)
        with tempfile.NamedTemporaryFile(mode="w", dir=settings_dir, prefix=".smb-deficit-fleet-",
                                         delete=False) as staged:
            try:
                json.dump(record, staged, separators=(",", ":"))
                staged.flush()
                os.fsync(staged.fileno())
                staged.close()
                os.replace(staged.name, CACHE)
                directory = os.open(settings_dir, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(staged.name):
                    os.unlink(staged.name)
        return True
    return False


if __name__ == "__main__":
    try:
        with open("preferences.json") as source:
            preferences = json.load(source)
        if sys.argv[1:] == ["scope"]:
            scope, _, _ = context(preferences)
            print(scope)
        elif os.path.isfile(TRUST):
            fd = os.open(CACHE + ".lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if refresh(preferences, sys.stdin.buffer, time.time()):
                    print("Applied a verified fleet SMB deficit setting.")
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        pass
