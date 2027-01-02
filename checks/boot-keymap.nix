# The packaged first-boot programs: which keyboard does the disk prompt get?
{ pkgs }:
pkgs.runCommand "aurora-boot-keymap-check" { } ''
  ${pkgs.bash}/bin/bash ${./boot-keymap.sh} ${pkgs.aurora-firstboot}/lib/aurora/aurora-firstboot \
    ${pkgs.aurora-firstboot}/lib/aurora/aurora-initrd-root.sh
  touch "$out"
''
