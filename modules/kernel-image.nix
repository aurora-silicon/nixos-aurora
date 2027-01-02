# The trust list is generation-specific because boot.extraModulePackages
# contributes certificates only after NixOS aggregates the modules tree.
{ config, lib, options, pkgs, ... }:
let
  inherit (config.boot.kernelPackages) kernel rebuildImage;
  inherit (config.system) modulesTree;
  inherit (config.system.boot.loader) kernelFile;
  image = (rebuildImage { inherit modulesTree; }).overrideAttrs (old: {
    postInstall = (old.postInstall or "") + ''
      cp ${kernel}/aurora-source-commit "$out/"
      ${lib.getExe pkgs.python3} ${../kernel/verify-modules.py} \
        "$out/${kernelFile}" "${modulesTree}/lib/modules/${kernel.modDirVersion}" \
        ${lib.getExe pkgs.openssl}
    '';
  });
in {
  config = lib.mkIf (config.boot.kernel.enable && (kernel.auroraModuleCertificates or false)) {
    system.build.auroraKernelImage = image;
    # The stock kernel module links the original Image. Both GRUB and UKI
    # assembly read this generation link. Leave DTBs and headers on kernel.
    system.systemBuilderCommands = lib.mkAfter ''
      test -s ${image}/${kernelFile}
      ln -sfn ${image}/${kernelFile} "$out/kernel"
    '';
    # systemd-boot installs the kernel named in boot.json, not that link.
    boot.bootspec.writer = ''
      ${options.boot.bootspec.writer.default}
      ${lib.getExe pkgs.buildPackages.jq} --arg kernel ${lib.escapeShellArg "${image}/${kernelFile}"} \
        '."org.nixos.bootspec.v1".kernel = $kernel' "$out/boot.json" > "$out/boot.json.tmp"
      mv "$out/boot.json.tmp" "$out/boot.json"
    '';
  };
}
