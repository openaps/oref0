#!/usr/bin/env bash

source $(dirname $0)/oref0-bash-common-functions.sh || (echo "ERROR: Failed to run oref0-bash-common-functions.sh. Is oref0 correctly installed?"; exit 1)

# echo Starting ns-loop at $(date): && openaps get-ns-bg; sensors -u 2>/dev/null | awk '$NF > 85' | grep input || ( openaps ns-temptargets && echo -n Refreshed temptargets && openaps ns-meal-carbs && echo \\\" and meal-carbs\\\" && openaps upload )
# echo Starting ns-loop at $(date): && openaps get-ns-bg; openaps ns-temptargets && echo -n Refreshed temptargets && openaps ns-meal-carbs && echo \\\" and meal-carbs\\\" && openaps battery-status; cat monitor/edison-battery.json; echo; openaps upload

# main ns-loop
main() {
    echo
    echo Starting oref0-ns-loop at $(date):
    if grep "MDT cgm" openaps.ini 2>&1 >/dev/null; then
        check_mdt_upload
    else
        if glucose_fresh; then
            echo Glucose file is fresh
            cat cgm/ns-glucose.json | colorize_json '.[0] | { glucose: .glucose, dateString: .dateString }'
        else
            get_ns_bg
        fi
        overtemp && exit 1
        if highload && completed_recently; then
            echo Load high at $(date): waiting up to 5m to continue
            exit 2
        fi
    fi

    #pushover_snooze
    refresh_smb_deficit || true
    ns_temptargets || die "ns_temptargets failed"
    ns_meal_carbs || echo "ns_meal_carbs failed"
    battery_status
    local network_status_option=
    # Prefer the pilot's power evidence provider when configured.
    if [ ! -x /root/.config/openaps-power-test/network-evidence.sh ] \
        && [ -x /root/bin/rig-power-network-status.sh ] \
        && network_status && [ -s monitor/network-status.json ]; then
        network_status_option=' --network monitor/network-status.json'
    fi
    # openaps-locald: refresh pump status before device status
    if command -v openaps-locald-refresh-pump-status >/dev/null 2>&1; then
        openaps-locald-refresh-pump-status --myopenaps-dir "/root/myopenaps" || true
    fi
    upload
    touch /tmp/ns-loop-completed
    echo Completed oref0-ns-loop at $(date)
}

usage "$@" <<EOT
Usage: $self
Sync data with Nightscout. Typically runs from crontab.
EOT

function refresh_smb_deficit {
    [[ "${NIGHTSCOUT_HOST:-}" == https://* ]] || return 0
    local bin="$(dirname "$(readlink -f "$0")")"
    if [[ ! -r "$bin/oref0-smb-deficit.py" ]]; then
        local pump_loop
        pump_loop="$(command -v oref0-pump-loop)" || return 0
        bin="$(dirname "$(readlink -f "$pump_loop")")"
    fi
    local helper="$bin/oref0-smb-deficit.py"
    local fleet="$bin/oref0_smb_deficit_fleet.py"
    local scope
    scope="$(NIGHTSCOUT_HOST="$NIGHTSCOUT_HOST" python3 "$fleet" scope)"
    if [[ "$scope" =~ ^[a-f0-9]{64}$ ]]; then
        # Bound the indexed search to the beginning of fleet settings publication.
        local settings_query='find[created_at][$gte]=2026-12-05T00:00:00Z'
        settings_query="$settings_query&find[device]=openaps-smb-deficit-settings-$scope&count=20"
        NIGHTSCOUT_STRICT_READ=1 NIGHTSCOUT_DEBUG=0 NIGHTSCOUT_FORMAT=cat timeout 8 \
            ns-get devicestatus.json "$NIGHTSCOUT_HOST" "$settings_query" 2>/dev/null \
            | NIGHTSCOUT_HOST="$NIGHTSCOUT_HOST" python3 "$fleet"
    fi
    if [[ "$(NIGHTSCOUT_HOST="$NIGHTSCOUT_HOST" python3 "$helper" enabled)" == no ]]; then return 0; fi
    local query='find[device]=openaps-nutrition-energy&count=5'
    NIGHTSCOUT_STRICT_READ=1 NIGHTSCOUT_DEBUG=0 timeout 8 \
        ns-get devicestatus.json "$NIGHTSCOUT_HOST" "$query" 2>/dev/null \
        | NIGHTSCOUT_HOST="$NIGHTSCOUT_HOST" python3 "$helper" refresh
}

function pushover_snooze {
    URL=$NIGHTSCOUT_HOST/api/v1/devicestatus.json?count=100
    if [[ "${API_SECRET}" =~ "token=" ]]; then
        URL="${URL}&${API_SECRET}"
    else
        CURL_AUTH='-H api-secret:'${API_SECRET}
    fi

    if snooze=$(curl -s ${CURL_AUTH} ${URL} | jq '.[] | select(.snooze=="carbsReq") | select(.date>'$(date +%s -d "10 minutes ago")')' | jq -s .[0].date | noquotes); then
        #echo $snooze
        #echo date -Is -d @$snooze; echo
        touch -d $(date -Is -d @$snooze) monitor/pushover-sent
        ls -la monitor/pushover-sent
    fi
}


function get_ns_bg {
    # update 24h glucose file if it's 55m old or too small to calculate COB
    if ! file_is_recent cgm/ns-glucose-24h.json 54 \
        || ! jq . cgm/ns-glucose-24h.json | grep -c glucose | jq -e '. > 36' >/dev/null; then
        #nightscout ns $NIGHTSCOUT_HOST $API_SECRET oref0_glucose_since -24hours > cgm/ns-glucose-24h.json
        cp cgm/ns-glucose-24h.json cgm/ns-glucose-24h-temp.json
        run_remote_command "oref0-get-ns-entries cgm/ns-glucose-24h-temp.json $NIGHTSCOUT_HOST $API_SECRET 24" 2>&1 >cgm/ns-glucose-24h.json
    fi
    #nightscout ns $NIGHTSCOUT_HOST $API_SECRET oref0_glucose_since -1hour > cgm/ns-glucose-1h.json
    cp cgm/ns-glucose-1h.json cgm/ns-glucose-1h-temp.json
    run_remote_command "oref0-get-ns-entries cgm/ns-glucose-1h-temp.json $NIGHTSCOUT_HOST $API_SECRET 1" 2>&1 >cgm/ns-glucose-1h.json

    jq -s '.[0] + .[1]|unique|sort_by(.date)|reverse' cgm/ns-glucose-24h.json cgm/ns-glucose-1h.json > cgm/ns-glucose.json
    glucose_fresh # update timestamp on cgm/ns-glucose.json
    # if ns-glucose.json data is <10m old, no more than 5m in the future, and valid (>38),
    # copy cgm/ns-glucose.json over to cgm/glucose.json if it's newer
    valid_glucose=$(find_valid_ns_glucose)
    if echo $valid_glucose | grep glucose >/dev/null; then
        echo Found recent valid BG:
        echo $valid_glucose | colorize_json '.[0] | { glucose: .glucose, dateString: .dateString }'
        atomic_copy_if_newer cgm/ns-glucose.json cgm/glucose.json || return 1
    else
        echo No recent valid BG found. Most recent:
        cat cgm/ns-glucose.json | colorize_json '.[0] | { glucose: .glucose, dateString: .dateString }'
    fi

    # copy cgm/glucose.json over to monitor/glucose.json if it's newer
    atomic_copy_if_newer cgm/glucose.json monitor/glucose.json || return 1
    cat monitor/glucose.json | colorize_json '.[0] | { sgv: .sgv, dateString: .dateString }'
}

function completed_recently {
    file_is_recent /tmp/ns-loop-completed
}

function glucose_fresh {
    # check whether ns-glucose.json is less than 5m old
    touch -d "$(date -R -d @$(jq .[0].date/1000 cgm/ns-glucose.json))" cgm/ns-glucose.json
    file_is_recent cgm/ns-glucose.json
}

function find_valid_ns_glucose {
    run_remote_command 'json -f cgm/ns-glucose.json -c "minAgo=(new Date()-new Date(this.dateString))/60/1000; return minAgo < 10 && minAgo > -5 && this.glucose > 38"'
}

function ns_temptargets {
    #openaps report invoke settings/temptargets.json settings/profile.json >/dev/null
    nightscout ns $NIGHTSCOUT_HOST $API_SECRET temp_targets > settings/ns-temptargets.json.new
    cat settings/ns-temptargets.json.new | jq .[0].duration | egrep "[0-9]" >/dev/null && mv settings/ns-temptargets.json.new settings/ns-temptargets.json
    # TODO: merge local-temptargets.json with ns-temptargets.json
    #openaps report invoke settings/ns-temptargets.json settings/profile.json
    echo -n "Latest NS temptargets: "
    cat settings/ns-temptargets.json | colorize_json '.[0] | { target: .targetBottom, duration: .duration, start: .created_at }'
    # delete any local-temptarget files last modified more than 24h ago
    find settings/local-temptarget* -mmin +1440 -exec rm {} \;
    echo -n "Merging local temptargets: "
    cat settings/local-temptargets.json | colorize_json '.[0] | { target: .targetBottom, duration: .duration, start: .created_at }'
    jq -s '.[0] + .[1]|unique|sort_by(.created_at)|reverse' settings/ns-temptargets.json settings/local-temptargets.json > settings/temptargets.json
    echo -n "Temptargets merged: "
    cat settings/temptargets.json | colorize_json '.[0] | { target: .targetBottom, duration: .duration, start: .created_at }'

    dir_name=~/test_data/oref0-get-profile$(date +"%Y-%m-%d-%H%M")-ns
    #echo dir_name = $dir_name
    # mkdir -p $dir_name
    #cp  settings/settings.json settings/bg_targets.json settings/insulin_sensitivities.json settings/basal_profile.json preferences.json settings/carb_ratios.json settings/temptargets.json settings/model.json settings/autotune.json $dir_name

    run_remote_command 'oref0-get-profile settings/settings.json settings/bg_targets.json settings/insulin_sensitivities.json settings/basal_profile.json preferences.json settings/carb_ratios.json settings/temptargets.json --model=settings/model.json --autotune settings/autotune.json' | jq . > settings/profile.json.new || die "Couldn't refresh profile"
    if cat settings/profile.json.new | jq . | grep basal > /dev/null; then
        mv settings/profile.json.new settings/profile.json
    else
        die "Invalid profile.json.new after refresh"
    fi
}

# Leave meal.json to the pump loop, which reads the pump clock.
function ns_meal_carbs {
    #openaps report invoke monitor/carbhistory.json >/dev/null
    nightscout ns $NIGHTSCOUT_HOST $API_SECRET carb_history > monitor/carbhistory.json.new
    cat monitor/carbhistory.json.new | jq .[0].carbs | egrep "[0-9]" >/dev/null && mv monitor/carbhistory.json.new monitor/carbhistory.json
    # openaps-locald: merge local carbs before meal
    if command -v openaps-locald-merge-carbs >/dev/null 2>&1; then
        openaps-locald-merge-carbs --myopenaps-dir "/root/myopenaps"
    fi
    return 0
}

#sudo ~/src/EdisonVoltage/voltage json batteryVoltage battery > monitor/edison-battery.json
function battery_status {
    if [ -e ~/src/EdisonVoltage/voltage ]; then
        sudo ~/src/EdisonVoltage/voltage json batteryVoltage battery | tee monitor/edison-battery.json | colorize_json
    elif [ -e /root/src/openaps-menu/scripts/getvoltage.sh ]; then
        sudo /root/src/openaps-menu/scripts/getvoltage.sh | tee monitor/edison-battery.json | colorize_json
    elif [ -e monitor/low-battery.json ]; then
        low=$(cat monitor/low-battery.json)
        if [ "$low" = True ]; then
          echo '{"batteryVoltage":3000, "battery":9}' | tee monitor/edison-battery.json
        else
          echo '{"batteryVoltage":3680, "battery":50}' | tee monitor/edison-battery.json
        fi
    fi
}

# Publish only affirmative infrastructure Wi-Fi evidence. Unknown includes
# Bluetooth/USB tethering and hotspot mode, so consumers must not infer Wi-Fi
# merely because Nightscout is reachable.
function network_status {
    /root/bin/rig-power-network-status.sh > monitor/network-status.json
}

# echo -n Upload && ( openaps upload-ns-status; openaps upload-pumphistory-entries; openaps upload-recent-treatments ) 2>/dev/null >/dev/null && echo ed
function upload {
    upload_ns_status
    upload_recent_treatments || die "; NS treatments upload failed"
}

# grep -q iob monitor/iob.json && find enact/ -mmin -5 -size +5c | grep -q suggested.json && openaps format-ns-status && grep -q iob upload/ns-status.json && ns-upload $NIGHTSCOUT_HOST $API_SECRET devicestatus.json upload/ns-status.json
function upload_ns_status {
    set -o pipefail
    #echo Uploading devicestatus
    grep iob monitor/iob.json >/dev/null || die "IOB not found"
    # set the timestamp on enact/suggested.json to match the deliverAt time
    touch -d $(cat enact/suggested.json | jq .deliverAt | sed 's/"//g') enact/suggested.json
    if ! file_is_recent_and_min_size enact/suggested.json 10; then
        echo -n "No recent suggested.json found; last updated "
        ls -la enact/suggested.json | awk '{print $6,$7,$8}'
        return 1
    fi
    ns_status_file_name=ns-status$(date +"%Y-%m-%d-%T").json
    format_ns_status $ns_status_file_name && grep iob upload/$ns_status_file_name >/dev/null || die "Couldn't generate ns-status.json"
    /usr/local/bin/openaps-smb-status "upload/$ns_status_file_name" enact/bolused.json || true
    # Delete files older than 24 hours.
    find upload -maxdepth 1 -mmin +1440 -type f -name "ns-status*.json" -delete
    # Upload the files one by one according to their order.
    ls upload/ns-status*.json | while read -r file_name ; do
        if ! grep iob $file_name >/dev/null ; then
            #echo deleteing file $file_name
            rm $file_name
            continue
        fi
        ns-upload $NIGHTSCOUT_HOST $API_SECRET devicestatus.json $file_name | colorize_json '.[0].openaps.suggested | {BG: .bg, IOB: .IOB, rate: .rate, duration: .duration, units: .units}' || die "Couldn't upload devicestatus to NS"
        rm $file_name
    done
}

#ns-status monitor/clock-zoned.json monitor/iob.json enact/suggested.json enact/enacted.json monitor/battery.json monitor/reservoir.json monitor/status.json > upload/ns-status.json
# ns-status monitor/clock-zoned.json monitor/iob.json enact/suggested.json enact/enacted.json monitor/battery.json monitor/reservoir.json monitor/status.json --uploader monitor/edison-battery.json > upload/ns-status.json
# first parameter - ns_status file name
function format_ns_status {
    if [ -s monitor/edison-battery.json ]; then
        run_remote_command 'ns-status monitor/clock-zoned.json monitor/iob.json enact/suggested.json enact/enacted.json monitor/battery.json monitor/reservoir.json monitor/status.json --preferences preferences.json --uploader monitor/edison-battery.json'"${network_status_option:-}" > upload/$1
    else
        run_remote_command 'ns-status monitor/clock-zoned.json monitor/iob.json enact/suggested.json enact/enacted.json monitor/battery.json monitor/reservoir.json monitor/status.json --preferences preferences.json'"${network_status_option:-}" > upload/$1
    fi
    # Power network telemetry is independent of therapy content.
    local network_evidence status_tmp
    [ -x /root/.config/openaps-power-test/network-evidence.sh ] || return 0
    network_evidence=$(/root/.config/openaps-power-test/network-evidence.sh) || return 0
    status_tmp=$(mktemp "upload/.power-status.XXXXXX") || return 0
    if jq --argjson network "$network_evidence" '.uploader.network = $network' "upload/$1" > "$status_tmp"; then
        mv "$status_tmp" "upload/$1"
    else
        rm -f "$status_tmp"
    fi
}

#openaps format-latest-nightscout-treatments && test $(json -f upload/latest-treatments.json -a created_at eventType | wc -l ) -gt 0 && (ns-upload $NIGHTSCOUT_HOST $API_SECRET treatments.json upload/latest-treatments.json ) || echo \\\"No recent treatments to upload\\\"
function upload_recent_treatments {
    #echo Uploading treatments
    format_latest_nightscout_treatments || die "Couldn't format latest NS treatments"

    if test $(jq -r '.[] |.created_at + " " + .eventType' upload/latest-treatments.json | wc -l ) -gt 0; then
        ns-upload $NIGHTSCOUT_HOST $API_SECRET treatments.json upload/latest-treatments.json | colorize_json || die "Couldn't upload latest treatments to NS"
    else
        echo "No new treatments to upload"
    fi
}

function latest_ns_treatment_time {
    date -Is -d $(nightscout latest-openaps-treatment $NIGHTSCOUT_HOST $API_SECRET | jq -r .created_at)
}

#nightscout cull-latest-openaps-treatments monitor/pumphistory-zoned.json settings/model.json $(openaps latest-ns-treatment-time) > upload/latest-treatments.json
function format_latest_nightscout_treatments {
    latest_ns_treatment_time=$(latest_ns_treatment_time)
    historyfile=monitor/pumphistory-24h-zoned.json
    # TODO: remove this hack once we actually start parsing pump time change events
    if [[ $latest_ns_treatment_time > $(date -Is) ]]; then
        echo "Latest NS treatment time $latest_ns_treatment_time is 'in the future' / from a timezone east of here."
        latest_ns_treatment_time=$(date -Is -d "1 hour ago")
        echo "Uploading the last 10 treatments since $latest_ns_treatment_time"
        jq .[0:9] monitor/pumphistory-24h-zoned.json > upload/recent-pumphistory.json
        historyfile=upload/recent-pumphistory.json
    fi

    echo "Latest NS treatment: $latest_ns_treatment_time"
    nightscout cull-latest-openaps-treatments $historyfile settings/model.json $latest_ns_treatment_time > upload/latest-treatments.json
}

function check_mdt_upload {
    if [ -f /tmp/mdt_cgm_uploaded ]; then
        if [ $(to_epochtime $(jq .[0].dateString nightscout/glucose.json)) -gt $(date -r /tmp/mdt_cgm_uploaded +%s) ];then
            echo Found new MDT CGM data to upload:
            echo "BG: $(jq .[0].glucose nightscout/glucose.json)" "at $(jq .[0].dateString nightscout/glucose.json | noquotes)"
            mdt_upload_bg
        else
            echo No new MDT CGM data to upload
        fi
    elif [ -f nightscout/glucose.json ]; then
        mdt_upload_bg
    else
        echo No cgm data available
    fi
}

function mdt_upload_bg {
    echo Formating recent-missing-entries
    openaps report invoke nightscout/recent-missing-entries.json 2>&1 >/dev/null
    if grep "dateString" nightscout/recent-missing-entries.json 2>&1 >/dev/null; then
        echo "$(jq '. | length' nightscout/recent-missing-entries.json) missing entires found, uploading"
        openaps report invoke nightscout/uploaded-entries.json 2>&1 >/dev/null
        touch -t $(date -d $(jq .[0].dateString nightscout/glucose.json | noquotes) +%Y%m%d%H%M.%S) /tmp/mdt_cgm_uploaded
        echo "Uploaded $(jq '. | length' nightscout/uploaded-entries.json) missing entries"
        echo MDT CGM data uploaded
    else
        echo No missing entries found
    fi
}




main "$@"
