# vim: set ft=Dockerfile
#
# TopoLVM, upstream's image of the release the conf names with its
# `hypertopolvm` rebuilt from the release's source and two changes:
#
# - **A volume's root is `0770|setgid`.** `NodePublishVolume` sets the root of
#   every filesystem volume it mounts to `0777|setgid`, at every pod's start,
#   and nothing after it can narrow the mode: the kubelet's `fsGroup` only adds
#   bits, and a `restricted` pod neither owns the root nor holds
#   `CAP_FOWNER`. So the driver sets `0770|setgid`, and the `fsGroup` then
#   gives the root to the pod's group: `2770 0:<group>`, cluster/storage.md
#   §2's rule. Upstream's request for this, as a StorageClass parameter for the
#   root's mode, is topolvm/topolvm#1074.
# - **A volume with a source refused for room is `FailedPrecondition`.**
#   TopoLVM answers `ResourceExhausted`, on which the external provisioner
#   drops the claim's selected node for the scheduler to choose again. A
#   volume made from a source can be made on the source's node alone, and a
#   populator's prime has no pod for the scheduler to place, so nothing would
#   select its node again and the claim would stay pending for good.
#   `FailedPrecondition` is a final answer: the provisioner keeps the claim's
#   node and asks again, at most 5 minutes apart, until room appears, and
#   stops asking for a claim that was deleted. The refusal comes before
#   anything is made, so no volume is in progress for a later call to finish.
#
# Each change is a patch the build applies with `git apply`, which applies a
# hunk, at whatever offset, only where its context and the lines it replaces
# read as written, so a release that changed them fails the build rather than
# shipping a driver without the change. A release that only shifted them
# applies, and a green build says nothing of a second place the change is due:
# whether each patch still reaches every such place is read at each release
# (renovate.json5's note on the release's pull request).
#
# This image is a layer that goes whole: when a TopoLVM release carries
# topolvm/topolvm#1074, and either answers a volume with a source refused for
# room with a code the provisioner retries in place and drops once its claim
# is deleted, which `Unavailable` and `Aborted` are not, or runs under a
# provisioner that does not reschedule one, the chart returns to upstream's
# image, the class takes upstream's parameter for the root's mode, and this
# file, its conf, and every rule and line that names this image are removed
# with it.

# Upstream's image of the release, by the digest of its multi-arch index: the
# runtime, the CSI sidecars the chart runs from the same image, and the
# entrypoint and links the chart starts each component through.
ARG TOPOLVM_VERSION
ARG TOPOLVM_DIGEST
FROM ghcr.io/topolvm/topolvm-with-sidecar:${TOPOLVM_VERSION}@${TOPOLVM_DIGEST} AS upstream

# The Go line and Debian release upstream builds the release with (the
# `build-topolvm` stage of its `Dockerfile`), held there by a renovate bound.
# The release's source comes from Go's module proxy, which `go mod download`
# checks against sum.golang.org, so nothing is fetched unverified; its
# dependencies are checked against the release's own `go.sum`.
# `GOTOOLCHAIN=local` makes a release that asks for a newer Go fail the build
# rather than download a toolchain nothing pins.
FROM docker.io/library/golang:1.26-bookworm@sha256:3b99e9aac875be108f84977411858dff8155b1ee26f154a4c025139f7b3353ff AS build
ARG TOPOLVM_VERSION
ENV GOTOOLCHAIN=local
RUN set -eu; \
    go mod download "github.com/topolvm/topolvm@v${TOPOLVM_VERSION}"; \
    cp -R "$(go env GOMODCACHE)/github.com/topolvm/topolvm@v${TOPOLVM_VERSION}" /src; \
    chmod -R u+w /src
WORKDIR /src

# The root of a filesystem volume, in `nodePublishFilesystemVolume`.
RUN git apply --verbose <<'EOF'
--- a/internal/driver/node.go
+++ b/internal/driver/node.go
@@ -248,6 +248,6 @@ func (s *nodeServerNoLocked) nodePublishFilesystemVolume(req *csi.NodePublishVol
 			return status.Errorf(codes.Internal, "mount failed: volume=%s, error=%v", req.GetVolumeId(), err)
 		}
-		if err := os.Chmod(req.GetTargetPath(), 0777|os.ModeSetgid); err != nil {
-			return status.Errorf(codes.Internal, "chmod 2777 failed: target=%s, error=%v", req.GetTargetPath(), err)
+		if err := os.Chmod(req.GetTargetPath(), 0770|os.ModeSetgid); err != nil {
+			return status.Errorf(codes.Internal, "chmod 2770 failed: target=%s, error=%v", req.GetTargetPath(), err)
 		}
 	}
EOF

# The code `CreateVolume` answers with when the volume it was asked for, made
# from a source, is refused for room.
RUN git apply --verbose <<'EOF'
--- a/internal/driver/controller.go
+++ b/internal/driver/controller.go
@@ -280,8 +280,11 @@ func (s controllerServerNoLocked) CreateVolume(ctx context.Context, req *csi.Cre
 	volume, err := s.lvService.CreateVolume(ctx, node, deviceClass, lvcreateOptionClass, name, sourceName, requestCapacityBytes)
 	if err != nil {
-		_, ok := status.FromError(err)
+		st, ok := status.FromError(err)
 		if !ok {
 			return nil, status.Error(codes.Internal, err.Error())
 		}
+		if source != nil && st.Code() == codes.ResourceExhausted {
+			return nil, status.Error(codes.FailedPrecondition, st.Message())
+		}
 		return nil, err
 	}
EOF

# The external provisioner the release pins, which upstream's image runs:
# what it does with the code the patch above answers is decided there, and the
# patch applies as written whichever provisioner the release pins, so this
# step is what fails a release that moves it. When this fails, read again, at
# the version the release pins, `checkError` in external-provisioner's
# `pkg/controller/controller.go`, and `isInfeasibleError`,
# `provisionVolumeErrorHandling`, `syncClaim` and `syncClaimHandler` in the
# provisioner library its `go.mod` names: whether `FailedPrecondition` is
# still a final answer, on which the claim keeps its selected node, is asked
# again and is dropped once deleted, and whether `ResourceExhausted` still
# reschedules a claim made from a source, the second arm of the removal
# condition in the header. Raise the version here with that reading.
RUN grep -Fx 'EXTERNAL_PROVISIONER_VERSION := 6.2.1' versions.mk

# Upstream's build of the binary (`build/hypertopolvm` in its `Makefile`),
# stamped with the release as upstream stamps it, and the patched lines
# printed into the build's log.
RUN set -eu; \
    grep -n -F '0770|os.ModeSetgid' internal/driver/node.go; \
    grep -n -F 'codes.FailedPrecondition, st.Message()' internal/driver/controller.go; \
    go build -o /out/hypertopolvm \
        -ldflags "-w -s -X github.com/topolvm/topolvm.Version=${TOPOLVM_VERSION}" ./cmd/hypertopolvm

# Upstream's image with the binary replaced; the links to it that name each
# component are upstream's.
FROM upstream
COPY --from=build /out/hypertopolvm /hypertopolvm

# The build runs the binary through one of those links on every architecture
# it builds and reads back its version, so an image whose binary does not
# start, or is of another release than the conf names, is never published.
ARG TOPOLVM_VERSION
RUN /lvmd --version | grep -Fx "lvmd version ${TOPOLVM_VERSION}"
