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
# The merged file's `version`, the form it is written in, is the lower of the
# two. syncthing migrates the whole of a file whose form is older than its own
# when it starts, and nothing in a file that says it is new. So the template can
# be written in a new form before the instance has saved in it, and the folders
# and devices the instance keeps are migrated all the same.
#
# The merge records the file it installs as the initial state beside the
# configuration, as `config.xml.installed`. A configuration file identical to
# that record, or to the rendered file, is still the initial state -- a file
# nothing has written since the merge installed it, whatever was rendered then
# -- and the rendered one is installed over it again. Whole bytes decide it,
# not a parse: an identical file is the one case that holds nothing but what
# the merge itself installed. The configuration is written before the record,
# so a run cut between the two leaves the rendered file, which the next run
# takes by the second comparison. A merge removes the record once its result is
# in place: the file is the instance's from then on, and none is recorded as
# installed.
#
# Any other configuration file that holds no device is refused, and left as
# it is: every configuration syncthing writes holds the instance's own
# device, and yq reads a file it cannot read whole -- emptied, or cut short --
# as nothing, so a merge over it would keep no device and no folder. The
# result is written beside the file and renamed over it, so a merge cut short
# leaves the file as it was.
set -eu
umask 077

config=$1
rendered=$2
installed=$config.installed

# The rendered configuration, installed as the instance's initial state, and
# then recorded as the file installed.
install_initial() {
    cp "$rendered" "$config.merged"
    mv "$config.merged" "$config"
    cp "$rendered" "$installed.new"
    mv "$installed.new" "$installed"
    exit 0
}

if [ ! -f "$config" ]; then
    echo "$config does not exist yet: installing the rendered configuration as its initial state"
    mkdir -p -m 0700 "${config%/*}"
    install_initial
fi

# `cmp` exits non-zero on a file it cannot read, the record where there is
# none among them, which reads here as a file that differs.
if cmp -s "$config" "$installed" || cmp -s "$config" "$rendered"; then
    echo "$config is the configuration the merge installed, which syncthing has not rewritten: installing the rendered configuration again as its initial state"
    install_initial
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
  load_xml(strenv(RENDERED)).configuration as $rendered
  | ([.configuration, $rendered] | map(.["+@version"] | to_number) | min) as $version
  | .configuration += $rendered
  | .configuration["+@version"] = $version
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
rm -f "$installed"
