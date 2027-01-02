{ pkgs }:
let
  # Changing the caller's compiler must reach the shared build settings,
  # including for the two-stage build's shader tools.
  llvmPackages = pkgs.llvmPackages_22;
  mesa = pkgs.mesa.override { inherit llvmPackages; };
  compilerSelected = builtins.elem "export CC=${llvmPackages.clang}/bin/clang"
    (pkgs.lib.splitString "\n" mesa.preConfigure);
  fexWithoutQt = pkgs.fex.override { withQt = false; };
  proton = pkgs.aurora-proton.override { inherit llvmPackages; };
  hasPatch = suffix: drv: builtins.any (patch: pkgs.lib.hasSuffix suffix (toString patch)) drv.patches;
in
assert pkgs.lib.assertMsg
  (builtins.all (tool: builtins.elem (pkgs.lib.getDev tool) proton.patchedNtdll.nativeBuildInputs)
    [ llvmPackages.clang-unwrapped llvmPackages.lld llvmPackages.llvm ])
  "Aurora Proton must use the caller's complete LLVM toolchain";
assert pkgs.lib.assertMsg
  (builtins.elem (pkgs.lib.cmakeBool "BUILD_FEXCONFIG" false) fexWithoutQt.cmakeFlags)
  "Aurora FEX must preserve the upstream withQt override";
assert pkgs.lib.assertMsg
  (builtins.all (drv: builtins.elem (pkgs.lib.cmakeBool "ENABLE_VIXL_DISASSEMBLER" true) drv.cmakeFlags)
    [ pkgs.fex fexWithoutQt ])
  "FEX API tests need VIXL disassembly with and without Qt";
assert pkgs.lib.assertMsg
  (pkgs.nqptp.version == "1.2.9"
    && builtins.any (patch: pkgs.lib.hasSuffix "-nqptp-1.2.9-idle-wakeups.patch" (toString patch)) pkgs.nqptp.patches)
  "nqptp must carry Fedora's idle-wakeup patch, which is made for 1.2.9";
assert pkgs.lib.assertMsg
  (pkgs.lib.versions.majorMinor pkgs.aurora-gst-plugins-good.version == "1.28"
    && hasPatch "-0004-v4l2-preserve-mplane-output-plane-offsets.patch" pkgs.aurora-gst-plugins-good)
  "aurora-gst-plugins-good must carry the V4L2 encoder fix, which is made for GStreamer 1.28";
assert pkgs.lib.assertMsg
  (hasPatch "-0012-aurora-report-fingerprint-storage-full.patch" pkgs.libfprint
    && hasPatch "-0005-aurora-report-data-full-without-garbage-collection.patch" pkgs.fprintd
    && (pkgs.fprintd.auroraNoEnrollGc or 0) >= 1)
  "libfprint reports DATA_FULL only beside an fprintd that never deletes a SEP print to make room";
assert pkgs.lib.assertMsg
  (pkgs.waydroid.version == "1.6.3"
    && hasPatch "-0001-gpu-map-apple-silicon-aurora-vulkan-drivers.patch" pkgs.waydroid
    && hasPatch "-0002-lxc-run-4k-containers-under-userpages.patch" pkgs.waydroid
    && hasPatch "-0003-images-support-system-vendor-overlays.patch" pkgs.waydroid
    && hasPatch "-0004-drivers-symlink-only-allocated-binderfs-nodes.patch" pkgs.waydroid)
  "waydroid must carry Aurora's Apple Silicon patches, which are made for 1.6.3";
assert pkgs.lib.assertMsg compilerSelected
  "Aurora Mesa must honor the caller's llvmPackages override";
assert pkgs.lib.assertMsg (!pkgs.aurora-camera-denoise.enableFraming
  && pkgs.aurora-camera-denoise-framing.enableFraming)
  "aurora-camera-denoise-framing must enable Center Stage framing while the minimal package stays lean";
pkgs.runCommand "aurora-package-overrides" { } "touch $out"
