'use strict';

function finiteNumber(value) {
    return (typeof value === 'number' || (typeof value === 'string' && value.trim() !== '')) &&
        Number.isFinite(Number(value));
}

function hasInsulinHistory(rows, start, end) {
    const pairedBasalDurations = new Set(rows.filter(row => row && row._type === 'TempBasalDuration' &&
        finiteNumber(row['duration (min)']) && Number(row['duration (min)']) > 0).map(row => row.timestamp));

    return rows.some(row => {
        if (!row) return false;
        const time = Date.parse(row.created_at || row.timestamp);
        if (!Number.isFinite(time) || time < start || time >= end) return false;

        const bolus = row.bolus && row.bolus._type === 'Bolus' ? row.bolus : row;
        if (bolus._type === 'Bolus') {
            return finiteNumber(bolus.amount) && Number(bolus.amount) > 0;
        }
        if (['Meal Bolus', 'Correction Bolus', 'Snack Bolus', 'Bolus Wizard'].indexOf(row.eventType) !== -1 ||
            row.enteredBy === 'xdrip' || row.enteredBy === 'HAPP_App') {
            if (finiteNumber(row.insulin) && Number(row.insulin) > 0) return true;
        }
        if (row.eventType === 'Temp Basal') {
            const rate = row.enteredBy === 'HAPP_App' || row.enteredBy === 'openaps://AndroidAPS' ? row.absolute :
                (typeof row.amount !== 'undefined' ? row.amount : row.rate);
            return finiteNumber(row.duration) && Number(row.duration) > 0 &&
                finiteNumber(rate) && Number(rate) >= 0;
        }
        return row._type === 'TempBasal' && row.temp !== 'percent' && typeof row.timestamp === 'string' &&
            finiteNumber(row.rate) && Number(row.rate) >= 0 && pairedBasalDurations.has(row.timestamp);
    });
}

module.exports = hasInsulinHistory;
