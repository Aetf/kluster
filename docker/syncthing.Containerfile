# vim: set ft=Dockerfile
#
# syncthing, built from the source of the upstream release the conf names the
# way upstream builds its own image, with one change: the C toolchain.
# syncthing is a cgo build whose index is SQLite, and SQLite allocates through
# the C library's `malloc`. Upstream links with Zig's, which from Zig 0.16
# never unmaps the small slabs it maps (syncthing/syncthing#10913), so the
# memory a process holds outside the Go heap grows with SQLite's work, and
# neither `GOMEMLIMIT` nor a memory limit bounds it. Here the toolchain is
# Alpine's gcc and musl, whose `malloc` is musl's own and returns freed memory
# to the kernel. The Go line, the build tags, the version `build.go` stamps
# and the runtime image are upstream's at the release.
#
# Once an upstream release is built with an allocator that returns memory,
# `versions:image-syncthing` returns to upstream's image, and this file, its
# conf, and every rule and line that names this image are removed with it.

# The Go line upstream builds the release with (`GO_VERSION` in its
# `.github/workflows/build-syncthing.yaml`), held there by a renovate bound.
# Alpine's, so the C compiler, linker and libc cgo uses are Alpine's gcc and
# musl.
FROM docker.io/library/golang:1.26-alpine@sha256:ecb67f987aa1a57794c91d19ade7ae0209f2f0f5496aaef9e6ae85ddf92d02ab AS build
RUN apk add --no-cache gcc musl-dev gpgv

# The release's source tarball and its detached signature, fetched by the
# release's tag, and syncthing's release key, pinned by its checksum. The
# tarball is unpacked only once the key's good signature over it is read back
# by the key's fingerprint: the signature file also carries one by an older
# key, which `gpgv` cannot check and so exits non-zero for. The tarball holds
# the release's `RELEASE` file, which `build.go` stamps as the version and the
# build reads back against the conf, and its modules vendored, so nothing else
# is fetched.
ARG SYNCTHING_VERSION
ADD --checksum=sha256:c38853d2ccb890ae428e1fbf05d8c8fe0ba6f560bd050e161fb4e5324cdb4a9b https://syncthing.net/release-key.gpg /tmp/release-key.gpg
ADD https://github.com/syncthing/syncthing/releases/download/v${SYNCTHING_VERSION}/syncthing-source-v${SYNCTHING_VERSION}.tar.gz /tmp/source.tar.gz
ADD https://github.com/syncthing/syncthing/releases/download/v${SYNCTHING_VERSION}/syncthing-source-v${SYNCTHING_VERSION}.tar.gz.asc /tmp/source.tar.gz.asc
RUN set -eu; \
    gpgv --status-fd 1 --keyring /tmp/release-key.gpg /tmp/source.tar.gz.asc /tmp/source.tar.gz > /tmp/gpgv.status || true; \
    awk -v key=FBA2E162F2F44657B38F0309E5665F9BD5970C47 \
        '$1 == "[GNUPG:]" && $2 == "VALIDSIG" && $NF == key { valid = 1 } END { exit !valid }' /tmp/gpgv.status; \
    mkdir /src; \
    tar -xzf /tmp/source.tar.gz -C /src --strip-components=1; \
    test "$(cat /src/RELEASE)" = "v${SYNCTHING_VERSION}"

# Upstream's build of the binary its image carries (the `docker-ghcr` job of
# that workflow): cgo, linked statically, the Linux build tags (`TAGS_LINUX`
# there), and `-no-upgrade`, which adds `noupgrade`. `-cc gcc` is the change.
# `GOTOOLCHAIN=local` makes a release that asks for a newer Go fail the build
# rather than download a toolchain nothing pins.
#
# The build then reads the binary's `.comment` section, where each compiler
# that built an object linked into it records itself, and refuses a binary in
# which anything but GCC did: the C linked in, musl's `malloc` among it, is
# then this toolchain's.
WORKDIR /src
RUN CGO_ENABLED=1 GOTOOLCHAIN=local BUILD_USER=docker \
    EXTRA_LDFLAGS='-linkmode=external -extldflags=-static' \
    go run build.go -tags 'sqlite_omit_load_extension sqlite_dbstat netgo osusergo' -cc gcc -no-upgrade build syncthing
RUN set -eu; \
    readelf -p .comment syncthing | sed -n 's/^ *\[ *[0-9a-f]*\] *//p' > /tmp/comment; \
    grep -q '^GCC: ' /tmp/comment; \
    if grep -v '^GCC: ' /tmp/comment; then exit 1; fi

# Upstream's runtime image at the release (its `Dockerfile`), without the
# labels that name upstream as the image's vendor and the health check, which
# an OCI image does not carry. The entrypoint is upstream's, from the same
# tarball: started as root it drops to `PUID`:`PGID`, and started as any other
# user it runs the binary as that user.
FROM docker.io/library/alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
RUN apk add --no-cache ca-certificates curl libcap su-exec tzdata
COPY --from=build /src/syncthing /bin/syncthing
COPY --from=build /src/script/docker-entrypoint.sh /bin/entrypoint.sh
RUN chmod 755 /bin/entrypoint.sh
ENV PUID=1000 PGID=1000 HOME=/var/syncthing
ENV STGUIADDRESS=0.0.0.0:8384
ENV STHOMEDIR=/var/syncthing/config
EXPOSE 8384 22000/tcp 22000/udp 21027/udp
VOLUME ["/var/syncthing"]

# The build runs the binary through the entrypoint as `PUID`:`PGID`, the path
# a pod that starts as a non-root user takes, on every architecture it builds,
# and reads back its version, so an image whose entrypoint or binary does not
# start, or is of another release than the conf names, is never published.
ARG SYNCTHING_VERSION
RUN set -eu; \
    su-exec "${PUID}:${PGID}" /bin/entrypoint.sh /bin/syncthing --version | grep -q "^syncthing v${SYNCTHING_VERSION} "; \
    su-exec "${PUID}:${PGID}" /bin/entrypoint.sh /bin/syncthing --help > /dev/null

ENTRYPOINT ["/bin/entrypoint.sh", "/bin/syncthing"]
