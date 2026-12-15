{ lib, stdenv, meson, ninja, pkg-config, pipewire, coreutils, opencv4, enableFraming ? false, src, pin }:
stdenv.mkDerivation {
  pname = "aurora-camera-denoise${lib.optionalString enableFraming "-framing"}";
  inherit (pin) version;
  inherit src;
  nativeBuildInputs = [ meson ninja pkg-config ];
  buildInputs = [ pipewire ] ++ lib.optionals enableFraming [ opencv4 ];
  mesonFlags = [
    "-Ddaemon=enabled"
    # The optional Vulkan temporal backend stays out, as on Fedora and Arch.
    "-Dgpu=disabled"
    "-Dframing=${if enableFraming then "enabled" else "disabled"}"
    "-Dsysconfdir=/etc"
    "-Dsystemduserunitdir=${placeholder "out"}/lib/systemd/user"
  ];
  # checkPhase runs upstream's unit test: no unit for root or system users
  # (the greeter), bounded restarts (camera-denoise#8), and the framing
  # detector checks when enableFraming is true.
  doCheck = true;
  postInstall = ''
    substituteInPlace $out/lib/systemd/user/aurora-camera-denoise.service \
      --replace-fail "ExecReload=/bin/kill" "ExecReload=${coreutils}/bin/kill"
    test -s $out/share/wireplumber/wireplumber.conf.d/99-aurora-camera-denoise.conf
  '' + lib.optionalString enableFraming ''
    test -s $out/lib/aurora-camera-denoise/libaurora-camera-framing.so
    test -s $out/share/aurora-camera-denoise/framing/face_detection_yunet_2023mar.onnx
  '';
  passthru = {
    inherit (pin) commit;
    inherit enableFraming;
  };
  meta = {
    description = "PipeWire filter that denoises the built-in camera in low light";
    homepage = "https://github.com/aurora-silicon/camera-denoise";
    license = lib.licenses.mit;
    mainProgram = "aurora-camera-denoise";
    platforms = [ "aarch64-linux" ];
  };
}
