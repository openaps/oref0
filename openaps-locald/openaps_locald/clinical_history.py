"""Bounded history pages for the authenticated maintenance carrier."""
from __future__ import print_function

import base64
import binascii
import hashlib
import json
import re
import sqlite3

from .bg_readings import _payload
from .config import accepted_patient_ids
from .pump_history import _event_sort_millis, _iso_to_millis, _millis_to_iso, read_pumphistory_payload

HISTORY_KINDS = ("bg_readings", "pump_history")
MAX_PAGE_ROWS = 32
MAX_CURSOR_LENGTH = 256
MAX_PAGE_SECTION_BYTES = 16 * 1024
RECENT_BG_ROWS = 8
MAX_RECENT_BG_BYTES = 4096
WIRE_BG_FIELDS = (
    "reading_id", "transmitter_id", "sensor_id", "sensor_start_date",
    "timestamp", "received_at", "sgv", "direction", "trend_rate_mgdl_minute",
    "source", "source_device_id", "collector_channel",
)
PUMP_ARRAYS = (
    ("insulin_events", "date"),
    ("bolus_events", "date"),
    ("pump_suspend_segments", "start_date"),
)


def _json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _encode_cursor(kind, key):
    token = base64.urlsafe_b64encode(_json_bytes([kind, key])).decode("ascii").rstrip("=")
    if len(token) > MAX_CURSOR_LENGTH:
        raise ValueError("history cursor too long")
    return token


def _decode_cursor(kind, token):
    if token is None:
        return None
    if (not isinstance(token, str) or len(token) > MAX_CURSOR_LENGTH
            or not re.match(r"^[a-zA-Z0-9_-]+\Z", token)):
        raise ValueError("invalid history cursor")
    try:
        schema, key = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode("ascii"))
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        raise ValueError("invalid history cursor")
    if schema != kind or not isinstance(key, list):
        raise ValueError("invalid history cursor")
    if kind == "bg_readings":
        valid = (len(key) == 2 and isinstance(key[0], str)
                 and re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z\Z", key[0])
                 and isinstance(key[1], str) and re.match(r"^[0-9a-f]{64}\Z", key[1]))
    else:
        valid = (len(key) == 4 and type(key[0]) is int and 0 <= key[0] < 10 ** 14
                 and key[1] in [name for name, _ in PUMP_ARRAYS]
                 and isinstance(key[2], str) and re.match(r"^[0-9a-f]{64}\Z", key[2])
                 and type(key[3]) is int and 0 <= key[3] < 10 ** 6)
    if not valid:
        raise ValueError("invalid history cursor")
    return tuple(key)


def _bg_reading(event, timestamp):
    payload = event["payload"]
    compact = {field: payload[field] for field in WIRE_BG_FIELDS if payload.get(field) is not None}
    compact["event_id"] = event["event_id"]
    compact["timestamp"] = timestamp
    return compact


def _normalized_bg_time(event):
    payload = event.get("payload") or {}
    for value in (payload.get("timestamp"), payload.get("dateString"), event.get("effective_at")):
        millis = _iso_to_millis(value)
        if millis is not None:
            return "{}.{:03d}Z".format(_millis_to_iso(millis)[:19], millis % 1000)
    return None


def _bg_key(timestamp, event_id):
    return timestamp, hashlib.sha256(event_id.encode("utf-8")).hexdigest()


def _select_bg_rows(config, db, upper, limit):
    """Order by measured time over the full patient-scoped DB, independent of hash/arrival order."""
    patients = sorted(accepted_patient_ids(config))
    placeholders = ",".join("?" for _ in patients)
    # Compute in SQL so older rigs do not decode retained JSON rows in Python
    # on every opportunistic sync. ID order is used only to break sample ties.
    # The deterministic hash is registered under the same connection lock.
    statement = """
        SELECT measured, identifier, event_json FROM (
            SELECT COALESCE(
                strftime('%Y-%m-%dT%H:%M:%fZ', json_extract(event_json, '$.payload.timestamp')),
                strftime('%Y-%m-%dT%H:%M:%fZ', json_extract(event_json, '$.payload.dateString')),
                strftime('%Y-%m-%dT%H:%M:%fZ', json_extract(event_json, '$.effective_at'))
            ) AS measured, openaps_history_id(event_id) AS identifier, event_json
            FROM events WHERE event_type = 'bg_reading' AND patient_id IN ({})
        ) WHERE measured IS NOT NULL
    """.format(placeholders)
    params = list(patients)
    if upper is not None:
        statement += " AND (measured < ? OR (measured = ? AND identifier < ?))"
        params.extend((upper[0], upper[0], upper[1]))
    statement += " ORDER BY measured DESC, identifier DESC LIMIT ?"
    params.append(limit)
    with db.lock:
        db.conn.create_function(
            "openaps_history_id", 1, lambda event_id: _bg_key(None, event_id)[1]
        )
        try:
            rows = db.conn.execute(statement, params).fetchall()
        except sqlite3.OperationalError as error:
            if "no such function: json_extract" not in str(error):
                raise
            rows = None
        if rows is None:
            # Older SQLite builds may omit JSON1.
            raw_rows = db.conn.execute(
                "SELECT event_json FROM events WHERE event_type = 'bg_reading' AND patient_id IN ({})".format(
                    placeholders
                ), patients
            ).fetchall()
    if rows is not None:
        return [((row[0], row[1]), _bg_reading(json.loads(row[2]), row[0])) for row in rows]
    selected = []
    for (body,) in raw_rows:
        event = json.loads(body)
        measured = _normalized_bg_time(event)
        if measured is not None:
            key = _bg_key(measured, event["event_id"])
            if upper is None or key < upper:
                selected.append((key, _bg_reading(event, measured)))
    return sorted(selected, key=lambda row: row[0], reverse=True)[:limit]


def recent_bg_payload(config, db):
    rows = _select_bg_rows(config, db, None, RECENT_BG_ROWS)
    payload = _payload(config, [])
    for _, reading in rows:
        payload["bg_readings"].append(reading)
        if len(_json_bytes(payload)) > MAX_RECENT_BG_BYTES:
            payload["bg_readings"].pop()
            break
    return payload


def _pump_rows(config, upper, limit):
    # Normalize the full retained pump history before slicing. Otherwise a
    # page edge can separate a basal from its duration, or suspend from resume.
    payload = read_pumphistory_payload(config, limit=None)
    ordering = []
    occurrence = {}
    for array, date_field in PUMP_ARRAYS:
        for event in payload[array]:
            date = _event_sort_millis(event, date_field)
            if date < 0:
                continue
            # A suspend can acquire an end while catch-up is in progress.
            # Keep its identity and position tied to the measured start.
            identity = {date_field: event[date_field]} if array == "pump_suspend_segments" else event
            digest = hashlib.sha256(_json_bytes(identity)).hexdigest()
            prefix = (date, array, digest)
            index = occurrence.get(prefix, 0)
            occurrence[prefix] = index + 1
            key = prefix + (index,)
            if upper is None or key < upper:
                ordering.append((key, event))
        payload[array] = []
    return payload, sorted(ordering, key=lambda row: row[0], reverse=True)[:limit]


def clinical_history_page(config, db, kind, token, limit):
    if kind not in HISTORY_KINDS or not 1 <= limit <= MAX_PAGE_ROWS:
        raise ValueError("invalid history page")
    upper = _decode_cursor(kind, token)
    if kind == "bg_readings":
        section = _payload(config, [])
        rows = _select_bg_rows(config, db, upper, limit + 1)
    else:
        section, rows = _pump_rows(config, upper, limit + 1)

    # Leave room for the maintenance envelope and the TLS frame even when
    # compression is unhelpful. Account for every removed row in the cursor.
    included = []
    for key, value in rows[:limit]:
        array = kind if kind == "bg_readings" else key[1]
        section[array].append(value)
        if len(_json_bytes(section)) > MAX_PAGE_SECTION_BYTES:
            section[array].pop()
            if not included:
                raise ValueError("history row exceeds page budget")
            break
        included.append(key)
    next_cursor = _encode_cursor(kind, included[-1]) if len(included) < len(rows) else None
    if kind == "pump_history":
        section["partial"] = upper is not None or next_cursor is not None
        # These represent raw-record counts. A normalized page can include both
        # components of one raw temp and a completed suspend interval.
        del section["selected_record_count"]
    return section, next_cursor
