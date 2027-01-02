{ pkgs, ... }:
{
  # The logind lid policy for kernel-selected deep sleep, as
  # aurora-m5-platform-config sets it on Fedora and ALARM (m5-platform/README.md):
  # when /sys/power/mem_sleep reads [deep], the lid suspends on battery and
  # on AC; HandleLidSwitchDocked is left at systemd's default (ignore) so
  # clamshell mode stays awake. Kernels that select s2idle keep the normal
  # lid settings; the sleep mode itself is the kernel's.
  systemd.packages = [ pkgs.aurora-m5-platform-config ];
  systemd.services.aurora-m5-sleep-policy.wantedBy = [ "sysinit.target" ];
}
