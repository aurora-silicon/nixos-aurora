# AVD VA-API driver

Aurora NixOS packages Aurora's `aurora-silicon/libva-v4l2_request` (`avd-fixes`
branch, pinned in [`sources.json`](../sources.json)) as `libva-v4l2-request-avd`
for Apple Video Decoder (AVD) stateless decode and Apple Video Encoder (AVE)
stateful H.264/HEVC encode. The package is part of the graphics driver closure,
which exposes these names to libva:

```text
/run/opengl-driver/lib/dri/v4l2_request_drv_video.so
/run/opengl-driver/lib/dri/aurora_drv_video.so -> v4l2_request_drv_video.so
/run/opengl-driver/lib/dri/aurora-agx_drv_video.so -> v4l2_request_drv_video.so
```

The relative aliases match Aurora's render-node driver names (`aurora` for
`drm/asahi` and `aurora-agx` for `drm/aurora`), so
normal discovery selects the driver. The module sets no global
`LIBVA_DRIVER_NAME`, browser preference, permission rule, or sandbox exception.
It sets `GST_VA_ALL_DRIVERS=1` (preserving any explicit user value) via
`environment.extraInit` and `/etc/environment.d/60-aurora-vaapi.conf` so
GStreamer's `gst-plugin-va` accepts the `v4l2_request` driver alongside
Intel/AMD/NVIDIA drivers. It supersedes the older opt-in package supplied by
the Apple-silicon module without enabling that module's global driver override.

## Checking hardware decode

Confirm VA-API discovers the `aurora` driver without manual overrides:

```sh
env -u LIBVA_DRIVER_NAME vainfo --display drm
```

To test playback with hardware decoding in `mpv`:

```sh
mpv --hwdec=vaapi /path/to/video.mp4
```

Use `--hwdec=vaapi-copy` if a video filter requires frames copied back to system
memory.

## Firefox

Firefox's RDD sandbox does not admit the media controller node and the four
media/request ioctls that `libva-v4l2-request` needs, and it rejects `sysinfo`,
without which Mesa's zink driver cannot create the GBM device behind VA-API
DMABuf surfaces, so stock Firefox decodes in software. The overlay adds
`patches/firefox-rdd-v4l2-request.patch` (Mozilla bug 2080696 plus the RDD
`sysinfo` patch, the same file as fedora-aurora and alarm-aurora) to
`firefox-unwrapped`; nixpkgs' `firefox`, and so `programs.firefox`, wraps it.
CI builds it as the `firefox` output and the Aurora cache serves it, so every
nixpkgs update that moves Firefox rebuilds it. It is built without PGO and
LTO, as Fedora and Arch Linux ARM build Firefox on aarch64: nixpkgs' PGO build
compiles Firefox twice and does not finish inside a CI runner's 6 hour limit.
