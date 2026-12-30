# vim: set ft=Dockerfile
#
# GitHub's self-hosted runner, with podman for the jobs that build and run
# containers.
#
# The podman is a rootful one, and it runs without a privileged pod where the
# pod has a user namespace of its own, whose root is an unprivileged user of the
# node. A rootless podman would need `/dev/net/tun`, which a pod in a user
# namespace cannot be given.
#
# What the pod has to bring, since no image can:
#
# - root, `SYS_ADMIN` and the network capabilities, in that user namespace;
# - `SYS_PTRACE`, in that user namespace too, so it reaches the pod's own
#   processes and nothing outside. `podman exec` and a container's health check
#   enter the namespaces of a process that runs as another user, as Postgres
#   does in its container, and the kernel refuses that without it (`ptrace(2)`,
#   "Ptrace access mode checking");
# - an unmasked `/proc`: the kernel refuses the `/proc` of a container inside
#   the pod while parts of the pod's own are covered;
# - a volume at `/var/lib/containers`: podman's overlay store does not stack on
#   the overlay the pod's own root filesystem is;
# - mode 1777 on whatever it mounts over `/tmp` and `/var/tmp`. The image's own
#   two have it, and a mount hides them. `apt-get` fetches and verifies as the
#   user `_apt`, which writes under `/tmp`, so on a root-owned 0755 `/tmp` every
#   `apt-get update` in a job fails, calling the repositories unsigned.
ARG ACTIONS_RUNNER_VERSION
ARG ACTIONS_RUNNER_DIGEST
FROM ghcr.io/actions/actions-runner:${ACTIONS_RUNNER_VERSION}@${ACTIONS_RUNNER_DIGEST}

# Upstream's image ends as the user `runner`; this one's podman is root's. The
# runner's `run.sh` refuses root unless the variable holds a value.
USER 0:0
ENV RUNNER_ALLOW_RUNASROOT=1
WORKDIR /home/runner

# podman, with `crun` for its runtime, and a C toolchain for the jobs that
# compile.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential podman; \
    rm -rf /var/lib/apt/lists/*

# What podman has to leave out inside the pod. The base's Ubuntu 24.04 carries
# podman 4.9.3, which builds with buildah 1.33.5, and crun 1.14.1, and the
# reasons are read off their source.
#
# - `cgroups`: the pod's `/sys/fs/cgroup` is read-only, so podman cannot make a
#   container a cgroup of its own. Without one it stays in the pod's, whose
#   limits then hold everything a job starts. Goes when the pod is given a
#   cgroup it can write.
# - `keyring`: crun joins a new session keyring for each container unless podman
#   passes `--no-new-keyring`, and fails the container on any refusal but
#   `ENOSYS`. The runtime's default seccomp profile refuses `keyctl` with
#   `EPERM`. A build in such a pod passes the flag by itself. Goes when that
#   profile admits `keyctl`.
# - `no_pivot_root`: that profile refuses `pivot_root` too, whatever
#   capabilities the pod has. With `--no-pivot`, crun moves the container's root
#   over `/` and changes root into it. That is the weaker jail, and the pod,
#   not a container inside it, is what confines a job. Goes when the profile
#   admits `pivot_root`.
# - `env`: `podman build` in this release hands buildah nothing of
#   `no_pivot_root`, and buildah reads the environment's `BUILDAH_NOPIVOT` in
#   its place. podman sets the variables listed here for itself, so it holds
#   for a job's step that drops its environment, as `sudo` does. Goes with
#   `no_pivot_root`, or once the base carries podman 5.4 or later, whose builds
#   read that setting.
#
# No package ships this file: the distribution's own is
# `/usr/share/containers/containers.conf`, which podman reads first.
RUN printf '%s\n' \
    '[containers]' \
    'cgroups = "disabled"' \
    'keyring = false' \
    '[engine]' \
    'no_pivot_root = true' \
    'env = ["BUILDAH_NOPIVOT=1"]' \
    > /etc/containers/containers.conf

# The build starts the runner, through the script a pod runs, and podman on
# every architecture it builds, and reads back the runner's release. So an image
# whose runner does not start, or is of another release than the conf names, or
# whose podman cannot parse its configuration, is never published. The call
# leaves a log and a copy of the script's helper behind.
ARG ACTIONS_RUNNER_VERSION
RUN set -eu; \
    ./run.sh --version | grep -Fx "${ACTIONS_RUNNER_VERSION}"; \
    rm -r _diag run-helper.sh; \
    podman --version
