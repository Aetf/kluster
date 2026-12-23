#!/bin/sh
# The GPU canary's `video` container (`kluster.components.gpu.canary`): it
# encodes a second of generated video on the GPU.
#
# It passes when some render node under /dev/dri is a character device that it
# opens for reading, as the non-root user the pod runs as, and ffmpeg encodes
# on it: h264_qsv, on the device, fed through the upload filter. Nothing here
# encodes in software, so a GPU ffmpeg cannot encode on fails the run. A
# render node that is missing, or that it may not open, ends it with 1, and
# ffmpeg with ffmpeg's own status. Each open is in a subshell, so a refused one
# is a status to read rather than an error that ends the run.
set -u

user="uid $(id -u), gid $(id -g)"
found=
opened=
for node in /dev/dri/renderD*; do
    [ -c "${node}" ] || continue
    found="${found} ${node}"
    if (true < "${node}") 2>/dev/null; then
        opened="${node}"
        break
    fi
done
if [ -z "${opened}" ]; then
    ls -ln /dev/dri 2>&1
    if [ -z "${found}" ]; then
        echo "gpu-canary: FAILED — no render node under /dev/dri"
    else
        echo "gpu-canary: FAILED — could not open${found} for reading as ${user}"
    fi
    exit 1
fi

ffmpeg -nostdin -loglevel error \
    -init_hw_device "qsv=hw,child_device=${opened}" -filter_hw_device hw \
    -f lavfi -i testsrc2=size=1920x1080:rate=30:duration=1 \
    -vf format=nv12,hwupload=extra_hw_frames=64 -c:v h264_qsv -f null -
status=$?
if [ "${status}" -ne 0 ]; then
    echo "gpu-canary: FAILED — ffmpeg could not encode on ${opened} as ${user}: exit ${status}"
    exit "${status}"
fi
echo "gpu-canary: ok — encoded video on ${opened} as ${user}"
