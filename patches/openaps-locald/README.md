# Glucose history order

The separately deployed `openaps-locald` package feeds glucose history to
oref0. A delayed reading could leave those records out of chronological order
and cause the meal calculation to underestimate carbs on board. This patch
sorts the local and merged histories newest first, preserving the existing
source preference for duplicate readings.

From this oref0 checkout, stage a copy of the deployed daemon package and
check the patch before applying it:

```sh
patch_file="$PWD/patches/openaps-locald/glucose-history-order.patch"
cd /path/to/staged/openaps-locald
git apply --check "$patch_file"
git apply "$patch_file"
```

This branch contains the oref0 controller and carries the daemon change as a
patch because the daemon is installed separately.
