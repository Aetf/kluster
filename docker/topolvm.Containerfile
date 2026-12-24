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
#   stops asking for a claim that was deleted. No volume is then in progress
#   for a later call to finish: the refusal comes before anything is made, or,
#   for a copy that a restart of the node's driver left at its source's size,
#   after the driver has asked for that copy's deletion.
#
# Each change is a patch the build applies with `git apply`, which applies a
# hunk, at whatever offset, only where its context and the lines it replaces
# read as written, so a release that changed them fails the build rather than
# shipping a driver without the change. A release that only shifted them
# applies, and a green build says nothing of a second place the change is due:
# whether each patch still reaches every such place is read at each release
# (renovate.json5's note on the release's pull request).
#
# The build also holds source it does not change: what the workaround in the
# alert `PoolMissing` leans on (`_POOL_READ` in
# `src/kluster/components/monitoring/rules.py`), for a defect of the driver no
# series reports. A release that changes it, by a fix or otherwise, fails the
# build at the step that holds it, whose comment says what to read again.
# Those steps go with the workaround. Where this image goes first, they do not
# go with it: nothing else here reads the release's source, so they are given a
# job step of their own that fetches it before this file is removed, since the
# workaround then stands on upstream's image.
#
# This image is a layer that goes whole: when a TopoLVM release carries
# topolvm/topolvm#1074, and either answers a volume with a source refused for
# room with a code the provisioner retries in place and drops once its claim
# is deleted, which `Unavailable` and `Aborted` are not, or runs under a
# provisioner that does not reschedule one, the chart returns to upstream's
# image, the class takes upstream's parameter for the root's mode, and this
# file, its conf, and every rule and line that names this image are removed
# with it, the steps that hold `_POOL_READ`'s source aside while that
# workaround stands.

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

# What `_POOL_READ` leans on, which the steps below hold: one listing of the
# node's LVM that fails ends every later one while the pod stays ready, and the
# driver patches its `Node` after each listing, changed or not. Each step holds
# whole functions, wherever in their file they stand, because a line can stay
# as it is while the code around it changes what it does: a patch made only on
# a change is the same call under a condition. A step that fails prints the
# difference. Once what its comment names is read again at the new release,
# and `_POOL_READ` is changed or removed where the reading says so, the step
# takes the functions as the release has them.

# The goroutine that runs the watch of the embedded `lvmd`, which logs the
# error the watch ends with and drops it, and the one that asks for a listing
# every ten minutes. When this fails, read whether a watch that ended still
# leaves the process running with nothing to start it again, without which the
# workaround goes, as `_POOL_READ` says; whether the log still carries the line
# operations.md §12.3 searches for, `embedded channel watch error`; and whether
# the listings still come every ten minutes, which `POOL_READ_WINDOW` and the
# hold of `PoolMissing` are sized by.
RUN sed -n '/^func NewEmbeddedServiceClients(/,/^}$/p' internal/lvmd/embed.go >/tmp/held; \
    diff -u \
        --label '_POOL_READ in src/kluster/components/monitoring/rules.py leans on this: read it again as the comment at this step says' \
        --label 'internal/lvmd/embed.go of this release' \
        - /tmp/held <<'EOF'
func NewEmbeddedServiceClients(ctx context.Context, dcmapper *DeviceClassManager, ocmapper *LvcreateOptionClassManager) (
	proto.LVServiceClient,
	proto.VGServiceClient,
) {
	vgServiceServerInstance, notifier := NewVGService(dcmapper)
	lvServiceServerInstance := NewLVService(dcmapper, ocmapper, notifier)

	caller := &embeddedServiceClients{
		lvServiceServer: lvServiceServerInstance,
		vgServiceServer: vgServiceServerInstance,
	}
	caller.vgWatch = &embeddedChannelWatch{ctx: ctx, watch: make(chan any)}
	go func() {
		if err := caller.vgServiceServer.Watch(&proto.Empty{}, caller.vgWatch); err != nil {
			log.FromContext(ctx).Error(err, "embedded channel watch error")
		}
	}()

	go func() {
		ticker := time.NewTicker(10 * time.Minute)
		for {
			select {
			case <-ctx.Done():
				ticker.Stop()
				return
			case <-ticker.C:
				notifier()
			}
		}
	}()

	return caller, caller
}
EOF

# The listing, `send`, and the watch, which returns on the first `send` that
# fails. `send` is held too because a release can fix the defect there, by
# dropping an error of its own, or send only a listing that changed, and leave
# `Watch` as it is. When this fails, read whether a listing that failed still
# ends the watch, without which the workaround goes, and whether every listing
# that does not fail is still sent to `updateNode`, below, changed or not.
RUN { sed -n '/^func (s \*vgService) send(/,/^}$/p' internal/lvmd/vgservice.go; \
      sed -n '/^func (s \*vgService) Watch(/,/^}$/p' internal/lvmd/vgservice.go; } >/tmp/held; \
    diff -u \
        --label '_POOL_READ in src/kluster/components/monitoring/rules.py leans on this: read it again as the comment at this step says' \
        --label 'internal/lvmd/vgservice.go of this release' \
        - /tmp/held <<'EOF'
func (s *vgService) send(server proto.VGService_WatchServer) error {
	vgs, err := command.ListVolumeGroups(server.Context())
	if err != nil {
		return err
	}
	res := &proto.WatchResponse{}
	for _, vg := range vgs {
		vgFree, err := vg.Free()
		if err != nil {
			return status.Error(codes.Internal, err.Error())
		}
		vgSize, err := vg.Size()
		if err != nil {
			return status.Error(codes.Internal, err.Error())
		}

		pools, err := vg.ListPools(server.Context(), "")
		if err != nil {
			return status.Error(codes.Internal, err.Error())
		}

		for _, pool := range pools {
			dc, err := s.dcManager.FindDeviceClassByThinPoolName(vg.Name(), pool.Name())
			// we either get nil or ErrDeviceClassNotFound
			if errors.Is(err, ErrDeviceClassNotFound) {
				continue
			}

			// if we find a device class then it'll be a thin target
			tpi := &proto.ThinPoolItem{}
			pool, err := vg.FindPool(server.Context(), dc.ThinPoolConfig.Name)
			if err != nil {
				return status.Error(codes.Internal, err.Error())
			}
			tpu, err := pool.Usage(server.Context())
			if err != nil {
				return status.Error(codes.Internal, err.Error())
			}

			// used for updating prometheus metrics
			tpi.DataPercent = tpu.DataPercent
			tpi.MetadataPercent = tpu.MetadataPercent

			// used for annotating the node for capacity aware scheduling
			opb, err := tpu.FreeBytes(dc.ThinPoolConfig.OverprovisionRatio)
			if err != nil {
				return status.Errorf(codes.Internal, "failed to get pool usage: %v", err)
			}
			tpi.OverprovisionBytes = opb
			if dc.Default {
				res.FreeBytes = opb
			}

			// size bytes of the thinpool
			tpi.SizeBytes = tpu.SizeBytes

			// include thinpoolitem in the response
			res.Items = append(res.Items, &proto.WatchItem{
				DeviceClass: dc.Name,
				FreeBytes:   vgFree,
				SizeBytes:   vgSize,
				ThinPool:    tpi,
			})
		}

		dc, err := s.dcManager.FindDeviceClassByVGName(vg.Name())
		if errors.Is(err, ErrDeviceClassNotFound) {
			continue
		}

		spare := GetSpare(dc)
		if vgFree < spare {
			vgFree = 0
		} else {
			vgFree -= spare
		}

		if dc.Default {
			res.FreeBytes = vgFree
		}

		res.Items = append(res.Items, &proto.WatchItem{
			DeviceClass: dc.Name,
			FreeBytes:   vgFree,
			SizeBytes:   vgSize,
		})
	}
	return server.Send(res)
}
func (s *vgService) Watch(_ *proto.Empty, server proto.VGService_WatchServer) error {
	ch := make(chan struct{}, 1)
	num := s.addWatcher(ch)
	defer s.removeWatcher(num)

	// Initial notification on startup
	if err := s.send(server); err != nil {
		return err
	}

	for {
		select {
		case <-server.Context().Done():
			return server.Context().Err()
		case <-ch:
			if err := s.send(server); err != nil {
				return err
			}
		}
	}
}
EOF

# The patch of the `Node` after each listing, which is what `_POOL_READ` counts.
# When this fails, read whether every listing is still followed by a patch,
# changed or not: a release that patches only on a change makes `PoolMissing`
# fire for every idle node, so the alert reads something else before the
# release is deployed.
RUN sed -n '/^func (m \*metricsExporter) updateNode(/,/^}$/p' internal/runners/metrics_exporter.go >/tmp/held; \
    diff -u \
        --label '_POOL_READ in src/kluster/components/monitoring/rules.py leans on this: read it again as the comment at this step says' \
        --label 'internal/runners/metrics_exporter.go of this release' \
        - /tmp/held <<'EOF'
func (m *metricsExporter) updateNode(ctx context.Context, wc proto.VGService_WatchClient, ch chan<- NodeMetrics) error {
	for {
		res, err := wc.Recv()
		switch {
		case err == io.EOF:
			return nil
		case status.Code(err) == codes.Canceled:
			return nil
		case err == nil:
		default:
			return err
		}

		for _, item := range res.Items {
			if item.ThinPool != nil {
				ch <- NodeMetrics{
					DeviceClass:        item.DeviceClass,
					FreeBytes:          item.FreeBytes,
					SizeBytes:          item.SizeBytes,
					ThinPoolSizeBytes:  item.ThinPool.SizeBytes,
					DataPercent:        item.ThinPool.DataPercent,
					MetadataPercent:    item.ThinPool.MetadataPercent,
					DeviceClassType:    TypeThin,
					OverProvisionBytes: item.ThinPool.OverprovisionBytes,
				}
			} else {
				ch <- NodeMetrics{
					DeviceClass:     item.DeviceClass,
					FreeBytes:       item.FreeBytes,
					SizeBytes:       item.SizeBytes,
					DeviceClassType: TypeThick,
				}
			}
		}

		var nodeMetadata v1.PartialObjectMetadata

		nodeMetadata.SetGroupVersionKind(corev1.SchemeGroupVersion.WithKind("Node"))
		if err := m.client.Get(ctx, types.NamespacedName{Name: m.nodeName}, &nodeMetadata); err != nil {
			return err
		}

		if nodeMetadata.DeletionTimestamp != nil {
			meLogger.Info("node is deleting")
			break
		}
		nodeMetadata2 := nodeMetadata.DeepCopy()

		controllerutil.AddFinalizer(nodeMetadata2, topolvm.GetNodeFinalizer())

		nodeMetadata2.Annotations[topolvm.GetCapacityKeyPrefix()+topolvm.DefaultDeviceClassAnnotationName] = strconv.FormatUint(res.FreeBytes, 10)
		for _, item := range res.Items {
			var freeSize uint64
			if item.ThinPool != nil {
				freeSize = item.ThinPool.OverprovisionBytes
			} else {
				freeSize = item.FreeBytes
			}
			nodeMetadata2.Annotations[topolvm.GetCapacityKeyPrefix()+item.DeviceClass] = strconv.FormatUint(freeSize, 10)
		}
		if err := m.client.Patch(ctx, nodeMetadata2, client.MergeFrom(&nodeMetadata)); err != nil {
			return err
		}
	}

	return nil
}
EOF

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
