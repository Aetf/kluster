#!/bin/sh
# Merge the configuration the component renders into the one the instance
# keeps, as the init container of syncthing's pod
# (`kluster.components.apps.syncthing`). It runs in the `syncthing-config`
# image, yq's, which carries a busybox shell and no Python.
#
# $1 is the instance's configuration file, in the instance's home, and $2
# the rendered one; RETIRED_DEVICES holds the device IDs the instance drops,
# separated by spaces.
#
# Each top-level element the rendered file holds replaces the instance's
# whole, and every other element -- the devices, the folders -- stays as the
# instance keeps it. A retired device leaves the device list and every
# folder's list. An instance with no configuration yet takes the rendered one
# as its initial state, and a home that does not exist yet is created closed
# to group and other: syncthing holds its home at 0700, and the merge runs as
# syncthing's user, so the home is that user's from the start.
#
# A configuration file that exists and holds no device is refused, and left
# as it is: every configuration syncthing writes holds the instance's own
# device, and yq reads a file it cannot read whole -- emptied, or cut short --
# as nothing, so a merge over it would keep no device and no folder. The
# result is written beside the file and renamed over it, so a merge cut short
# leaves the file as it was.
set -eu
umask 077

config=$1
rendered=$2

if [ ! -f "$config" ]; then
    echo "$config does not exist yet: installing the rendered configuration as its initial state"
    mkdir -p -m 0700 "${config%/*}"
    cp "$rendered" "$config.merged"
    mv "$config.merged" "$config"
    exit 0
fi

# Only the check's exit status is read. It names an output format all the
# same, because yq warns whenever it reads a file under a named input format
# and no named output format. That format is YAML, which encodes whatever the
# check selects: yq's XML encoder refuses a list, which is what an instance
# holding more than one device selects.
if ! yq --input-format xml --output-format yaml -e '.configuration.device' "$config" >/dev/null; then
    echo "yq reads no device in $config, which is no configuration syncthing wrote whole; refusing to merge over it" >&2
    exit 1
fi

echo "merging the rendered configuration into $config"
RENDERED=$rendered yq --input-format xml --output-format xml --xml-attribute-prefix '+@' '
  (.configuration) += load_xml(strenv(RENDERED)).configuration
  | (strenv(RETIRED_DEVICES) | split(" ")) as $retired
  | del(
      ..
      | select(
          tag == "!!map"
          and (key == "device" or (parent | key) == "device")
          and (.["+@id"] as $id | $retired | any_c(. == $id))
        )
    )
' "$config" >"$config.merged"
mv "$config.merged" "$config"
