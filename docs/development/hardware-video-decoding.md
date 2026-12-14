# Build and troubleshoot hardware H.264 decoding

The Allwinner video engine uses the Cedrus driver and the stateless V4L2
Request API. Applications must supply parsed H.264 controls and reference
frames. An FFmpeg `h264_v4l2m2m` decoder uses a different API and cannot replace
the stateless userspace path.

## Kernel and device tree

The standard kernel enables `VIDEO_SUNXI=y` and `VIDEO_SUNXI_CEDRUS=m`.
Both board trees describe `video-codec@1c0e000`, its interrupt, CCU clocks,
and reset. The fixed-SRAM patch allows D1-family hardware to probe without a
switchable SRAM reference; other SRAM claim errors remain fatal.

The decoder uses a separate 64 MiB reusable CMA pool. Allocation is dynamic
within the first 256 MiB of DRAM, so existing reservations remain protected.
The pool does not replace the default display and USB CMA allocation. Reusable
CMA pages can serve movable allocations while idle, but active decode buffers
consume system memory outside the process RSS measurement.

Build the shared image with the [kernel build procedure](kernel-build.md).
Run its compiled-image audit to verify both decoder nodes and their memory
references. The configuration check rejects a build that silently disables
Cedrus because a Kconfig dependency is missing.

## Runtime assembly

`platform/rootfs/profiles/system/media-runtime.lock.json` pins Alpine APK
hashes and the selected runtime files. `media_runtime.py` installs these files
during Alpine assembly and records their provenance under
`/usr/share/k2-unlocked/media-runtime.json`. It excludes unrelated GStreamer
plugins. The runtime includes the parser, stateless decoder, video conversion,
rate selection, JPEG encoding, and diagnostic tools. It starts no service.

When updating the lock, verify shared-library dependencies against the pinned
Alpine base, retain library SONAME links, and include the plugin scanner.
Validate the exported filesystem with the same ARM userspace as the image.
Use the existing image build and cache workflow; the media lock and extraction
code are Alpine layer inputs.

## Verify device discovery

Load `sunxi-cedrus`, then inspect the kernel log and V4L2 device names. Cedrus
must register a decoder and bind its dedicated reserved-memory pool. USB camera
nodes are separate devices; their presence alone does not establish decoder
support. Discover nodes by driver or device name rather than fixed video indices.

Run `gst-inspect-1.0 v4l2slh264dec`. A loaded plugin with zero decoder features
usually means no suitable device is exposed, permissions prevent discovery, or
the kernel lacks the required API. Both the decoder video node and media
controller node need access through the `video` group. Validate as the service
user, not only as root. Rebuild a stale plugin registry after changing devices.

The [GStreamer decoder reference](https://gstreamer.freedesktop.org/documentation/v4l2codecs/v4l2slh264dec.html)
describes the supported input and output caps.

## Validate output and performance

Compare hardware and software output for identical inputs before benchmarking.
Convert both to the same raw pixel format and check frame count and pixel data.
Include camera-generated streams as well as a reproducible synthetic input.

For the performance comparison, keep capture mode, video delivery, JPEG quality,
snapshot frequency, and service load identical. Change only the decoder.
Record process CPU and peak RSS separately from system CPU, available RAM,
and CMA use. Check buffer release after closing the pipeline. Measure actual
frame delivery and errors; interrupt counts alone do not establish performance.

Measure snapshot processing time separately from camera acquisition and network
latency. State whether process startup is included and whether the input is a
fresh frame or a saved stream. Repeat the comparison and retain raw evidence
outside the repository.

## Kernel handoff

Kexec must receive the candidate device tree, including its decoder node and
memory pool, while preserving live firmware and display reservations. Loading
a replacement kernel with the old live tree can boot successfully while leaving
Cedrus without a device. Verify the live tree after the handoff.

Use the [kernel validation procedure](kernel-validation.md) for hardware checks.
A decoder test does not qualify boot switching or permit changing recovery
selection. Preserve installed slot filesystems and stop hardware-control
applications before a kernel transition.
