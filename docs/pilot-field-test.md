# oref0 pilot candidate

The local branch `field-test/pilot-candidate` starts from the previously documented meal-clock pilot. Its reference is `pilot-eb5-observed-source` at `56a778c7`. The older tag `pilot-observed-source` is the separate `df8ac465` rig capture. `observed/locald-3430f6bf` preserves the pilot's original installed daemon modules and launchers.

All verified checkout tips and relevant installed source lineages are ancestors of the candidate.

| Revision | Evidence |
| --- | --- |
| `3430f6bf` | Meal-clock pilot rig checkout |
| `6562d3c8`, `a97890c8` | Current and intermediate atomic pump-history checkout |
| `87cde012`, `df8ac465` | Other observed Stretch checkouts |
| `12e07600` | Current decision-time meal clock and signed SMB food-balance changes, including `39f4ceb1` and `473739fa` |
| `70c76814` | Source-equivalent installed Autotune input validation |
| `88385099` | Installed local daemon base |

The candidate records all four observed oref0 source trees and daemon variants in Git. The source snapshots verify file digests and executable bits across 171–172 observed paths per rig. The locald snapshots capture the packages preferred by the actual launchers, with 69–70 Python modules and five wrappers per rig. The source bundle includes no therapy profiles, patient records, or credentials.

## Selected behavior

- Keeps the pilot's complete `lib/` tree, including the stale-glucose temp-basal behavior. The alternate Stretch behavior remains in the corresponding observed refs.
- Keeps a single meal publisher in the decision path, after obtaining a current pump clock. One observed rig still had a Nightscout meal writer. Its source is captured for comparison.
- Carries over the installed glucose archive writer and newest-first ordering from `observed/locald-6562d3c8`. Carries over the validated HCI replies, bounded advertiser operations and exit-75 launcher behavior from `observed/locald-df8ac465`. The three advertiser files and one glucose-history file match those captured variants. The branch also includes the three byte-matched advertiser/recovery units and the verified recovery helper from the same Stretch rig. Other per-rig daemon differences remain in their observed refs, including divergent authorization diagnostics and transport variants. Their combination has no fleet-wide integrated test.
- Preserves peer admission, cold exact-peer recovery and witness-close behavior in the pilot's captured modules.
- Selects one current network evidence provider per cycle. The pilot's existing power evidence helper has priority. When the fallback helper is unavailable or fails, its cached file is omitted.
- Leaves the proposed `minGuardBG=999` fallback out. It has separate offline evidence. Its absence must be accounted for in any future decision to field-test dosing changes.

## Verification

- Byte-equal pilot and candidate IOB, meal, and determine-basal JSON using the repository's example inputs and the pilot's captured Node dependencies.
- Candidate and exact-pilot JavaScript suites on the same Mac host and dependency snapshot had the same eight failures, seven profile tests and one inherited shell utility test. Candidate passed 246 tests, and the exact pilot snapshot passed 243. Candidate-only shell coverage included Autotune validation and atomic pump history. Meal-clock and both SMB fixture suites also passed independently.
- All 14 targeted installed-daemon fixtures passed after incorporating the two validated fleet overlays. This covers advertiser timeout, glucose ordering, per-peer markers and cold recovery. Before incorporating those overlays, the two relevant fixture suites failed against the captured pilot modules.
- The broad daemon suite ran 273 tests per tree. Both had the same 38 errors and one failure on the Mac host. The candidate fixed the additional pilot failure in the late BLE backlog regression test.
- The pilot and `df8ac465` comparison rig had identical installed listener binary hashes. No radio command ran. The 90-second silence budget aborts the current loop attempt when silence cannot be established. Live startup and actual radio timing remain unverified.
- The package capture fixes 305 Node package manifests. The capture reports Node 9.11.2, npm 5.10.0, Python 3.5.3 and i686 on the pilot. Tests used a Mac host and Node 18, with the recorded JavaScript packages. The OS, kernel, service units, cron, and native tools are outside this reproduction.

Claude reviewed the candidate in requests `20261209T071005483335Z-4ef0c00e95e1` and `20261209T071552759121Z-74b53667a597`. The reviews prompted the listener hash comparison, fleet-overlay checks, network evidence selection, and complete exit-75 service chain. Offline fixtures verified the silence receipt, four network provider cases, and the captured units’ wiring to the installed launcher and retry timer.

## Reproduce offline

Use the Git bundle, dependency archive, package inventory, extraction helper, and SHA-256 file together in a protected directory. These commands build a local clone only.

```sh
shasum -a 256 -c SHA256SUMS
git clone --branch field-test/pilot-candidate pilot-candidate.bundle candidate
python3 extract-pilot-dependencies.py candidate
git -C candidate diff --exit-code pilot-eb5-observed-source HEAD -- lib
for rev in 3430f6bf a97890c8 6562d3c8 87cde012 df8ac465 12e07600 70c76814 88385099; do
    git -C candidate merge-base --is-ancestor "$rev" HEAD || exit 1
done
(
    cd candidate || exit
    export PATH="$PWD/bin:$PATH"
    export TZ=America/Los_Angeles
    ./node_modules/.bin/mocha --reporter dot tests/*.js
)
```

Use GNU coreutils on macOS for the shell fixtures. Run JavaScript parity on both candidate and captured-pilot checkouts with the same dependency archive and historical clock. The extraction helper validates archive paths, skips 78 rig-local symlinks, and validates package names and versions. Keep the capture private.

## Before a field trial

The read-only comparison confirmed the pilot lacks the advertiser OnFailure recovery unit and helper. Roll out the captured advertiser unit, recovery service and timer, and verified helper together with the daemon after deployment is authorized. Verify the pilot service selects the staged source and exercises the existing cooldown and active-link checks. Confirm normal startup, one complete normal decision and rollback from the exact pilot source and daemon reference using an agreed test window. The Stretch setup/install path has archived apt accommodations that relax repository authentication. Use the existing runtime for the initial pilot. No rig installation or restart was performed for this branch.
