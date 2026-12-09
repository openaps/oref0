'use strict';

// This detects overlapping uploads. It does not edit records or reconstruct pump doses.
const formatter = /^mm:\/\/openaps\/mm-format-ns-treatments(?:\.sh)?\//;

function units(value) {
    if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return null;
    const amount = Number(value);
    const tenths = Math.round(amount * 10);
    return amount > 0 && amount <= 25.5 && Math.abs(amount * 10 - tenths) < 1e-6 ? tenths : null;
}

function id(row) {
    return typeof row._id === 'string' ? row._id : row._id && row._id.$oid;
}

function ordinary(row) {
    return row && /^(Correction|Meal|Snack|Normal) Bolus$|^Bolus$/.test(row.eventType) &&
        [row.duration, row.splitExt].every(value => value == null || Number(value) === 0);
}

function imported(row) {
    return /Imported from rig pump history|Confirmed pump history read over PurpleLink/.test(row.notes || '') ||
        /^rig_bolus_[a-f0-9]{16}$|^orangelink_[a-f0-9]{64}$/.test(row.openapsAppEventId || row.openaps_app_event_id || '') ||
        /^OpenAPS iOS (PurpleLink|OrangeLink)$/.test(row.enteredBy || '');
}

function findTreatmentOverlaps(rows, includeCompetingMatches = false) {
    const index = new Map();
    const formatted = [];
    for (const row of rows) {
        if (!ordinary(row) || !id(row)) continue;
        const time = Date.parse(row.created_at);
        const amount = units(row.insulin);
        if (!Number.isFinite(time) || amount === null) continue;
        const record = { row, id: id(row), time, amount };
        if (formatter.test(row.medtronic || '')) {
            formatted.push(record);
        } else if (imported(row)) {
            const key = time + '|' + amount;
            const copies = index.get(key) || [];
            copies.push(record);
            index.set(key, copies);
        }
    }

    const results = [];
    const reported = new Set();
    function record(kind, canonical, copy) {
        if (canonical.id === copy.id || (!includeCompetingMatches && reported.has(copy.id))) return;
        reported.add(copy.id);
        results.push({ kind, canonicalID: canonical.id, overlappingID: copy.id,
            time: new Date(copy.time).toISOString(), units: copy.amount / 10 });
    }

    for (const aggregate of formatted) {
        const bolus = aggregate.row.bolus;
        if (!bolus || bolus._type !== 'Bolus' || Number(bolus.duration || 0) !== 0 ||
            units(bolus.amount) !== aggregate.amount) continue;
        const componentTime = Date.parse(bolus.timestamp);
        const programmed = units(bolus.programmed);
        const offset = componentTime - aggregate.time;
        if (offset === 0) {
            for (const copy of index.get(aggregate.time + '|' + aggregate.amount) || []) {
                record('same-pump-clock-and-dose', aggregate, copy);
            }
        } else if (offset > 0 && offset <= 120000 && programmed !== null && programmed < aggregate.amount) {
            for (const copy of index.get(componentTime + '|' + programmed) || []) {
                record('formatter-component', aggregate, copy);
            }
        }
    }
    for (const copies of index.values()) {
        if (new Set(copies.map(copy => copy.id)).size < 2) continue;
        const ordered = copies.slice().sort((a, b) => a.id.localeCompare(b.id));
        for (const copy of ordered.slice(1)) record('same-pump-clock-and-dose', ordered[0], copy);
    }
    return results;
}

function reconcileFormatterCopies(rows) {
    const matches = findTreatmentOverlaps(rows, true);
    const byID = new Map();
    for (const row of rows) {
        const key = id(row);
        if (key) byID.set(key, byID.has(key) ? null : row);
    }
    const counts = new Map();
    for (const match of matches) {
        for (const key of [match.canonicalID, match.overlappingID]) {
            counts.set(key, (counts.get(key) || 0) + 1);
        }
    }
    const removed = new Set();
    for (const match of matches) {
        if (match.kind !== 'formatter-component' ||
            counts.get(match.canonicalID) !== 1 || counts.get(match.overlappingID) !== 1) continue;
        const canonical = byID.get(match.canonicalID);
        const copy = byID.get(match.overlappingID);
        // Keep the formatter's entire treatment. Only omit an insulin-only
        // history copy whose exact pump-clock component is already represented.
        if (!canonical || !copy || Number(copy.carbs || 0) !== 0 || copy.wizard || copy.square) continue;
        removed.add(match.overlappingID);
    }
    return { rows: rows.filter(row => !removed.has(id(row))), removedCount: removed.size };
}

module.exports = findTreatmentOverlaps;
module.exports.reconcileFormatterCopies = reconcileFormatterCopies;
