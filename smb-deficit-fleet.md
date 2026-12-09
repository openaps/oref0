# Fleet SMB deficit settings

The Nightscout sync reads one fleet policy for the configured patient, pump and
HTTPS Nightscout destination. Each rig uses its last verified policy offline. A
rig with no verified policy uses its own `smbDeficitGateEnabled` and
`smbDeficitThresholdKcal` preferences (defaults: `true` and `500`). Only the
source of those two settings changes. The existing SMB eligibility checks,
nutrition observation time limit and temp-basal path still apply.

## Provision a rig

Place a rig-owner-only (0600) JSON file at `settings/smb-deficit-fleet.json`
under its loop directory. The keys are:

- `destination`: lowercase hex SHA-256 of the HTTPS Nightscout base URL with
  trailing slashes removed.
- `patient_id`: the selected patient's identity in the app.
- `pump_identity`: the six-digit pump serial, matching `pump_serial` in the
  rig's preferences.
- `editor_keys`: an array of the authorized editors' base64-encoded P-256
  SubjectPublicKeyInfo DER public keys. Use the same authorized roster across
  rigs in this scope.
- `await_first_policy`: set to `true` when commissioning a rig that did not
  previously run this gate. It keeps suppression inactive until the first
  authorized fleet save takes effect. Omit it on a rig already using the local
  gate.

Install both helpers beside the pump-loop script before activating the shell
hooks. Update the actual Nightscout loop entry point on installations that use
a standalone launcher. Verify that each rig's Nightscout token can read device
status and that OpenSSL is installed. Do not copy another rig's preferences.
Run the two fixture tests with the staged `bin` directory as their argument.

The rig records its last applied revision in owner-only
`settings/smb-deficit-fleet-applied.json`. Verify that the same revision
appears on each rig after the first authorized save and subsequent Nightscout
sync. A rig that is offline can be checked after it reconnects. Keep the applied
file across normal cleanups so old policies cannot replace the last verified
setting. Confirm that the Nightscout deployment retains the latest device-status
policy for the full time a rig might be offline. If it prunes this collection,
the publisher must keep the current signed setting available.

## Publisher contract

Write a Nightscout `devicestatus` document with `device` set to
`openaps-smb-deficit-settings-<scope>`, `created_at` set to the issue time in UTC and
`openaps_smb_deficit_settings` containing:

- `scope`: lowercase hex SHA-256 of the UTF-8 schema, destination hash,
  patient ID and pump identity joined by newlines with no trailing newline.
- `editor`: lowercase hex SHA-256 of the UTF-8 string
  `ecdsa-p256-sha256`, a zero byte and the editor's public-key DER.
- `revision`: a random 32-character lowercase hexadecimal identifier.
- `issued_ms`: integer UTC Unix milliseconds, never reused for two saves from
  the same editor.
- `enabled`: a JSON boolean.
- `threshold_millikcal`: a nonnegative integer. For example, 500 kcal is
  encoded as 500000.
- `signature`: base64 of the DER ECDSA P-256 SHA-256 signature.

The signed bytes are the schema `openaps.smb-deficit-settings.v1` followed by
the scope, editor, revision, issued milliseconds, enable flag (`1` or `0`),
and threshold, in that order, separated by newlines and terminated by one
newline. Encode integers in base 10. The receiver orders revisions by issue
time, editor and revision. Read the latest verified settings before saving a new
pair so editing one setting preserves the other. Confirm the exact record by
readback after publishing. That confirms publication only. The applied file
confirms receipt on a rig.

## Applying the threshold

The rig compares `4 × COB (g) − signed nutrition balance (kcal)` to the
threshold. A deficit strictly above the threshold suppresses SMBs. The
calculation reads `mealCOB` before determine-basal and checks the pending
suggestion's `COB` before dispatch. When a fresh nutrition sample exists, an
SMB suggestion without valid COB is withheld. A disabled gate or unavailable
nutrition sample preserves the existing behavior.

See [Glucose history order](patches/openaps-locald/README.md) for the
separately deployed daemon patch that keeps the meal input newest first.
