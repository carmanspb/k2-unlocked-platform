# Verify developer one-time boot cleanup

Use this runbook on an authorized K2 Plus test printer to verify two paths.
A successful K2 Unlocked trial clears its temporary boot handler at startup.
If stock Creality returns with a consumed developer handler still present,
the compatibility check can restore the boot changes recorded by the installer.
Both paths use the same journal. It binds the saved settings to the printer
storage and preserves the default slot and both slot images.

Finish any print, set heater targets to zero, and let the printer cool.
Have physical access to the power switch and the model-specific recovery
procedure. Keep any earlier trial's folder and backups until its report
verifies restoration. See the [owner recovery steps](../user-guide/kernel-compatibility.md#recovery).

## Read the current boot state

Connect as root over SSH. On stock Creality, use the boot environment
configuration from the installed compatibility bundle.

```sh
config=/mnt/UDISK/k2-unlocked/kernel-test/bundle/fw_env.config
tr ' ' '\n' </proc/cmdline | grep -E '^(root=|k2_dev_origin=|k2_compatibility=)'
cat /sys/class/rtc/rtc0/device/flag
fw_printenv -c "$config" boot_partition root_partition boot_fastboot
fw_printenv -c "$config" k2_compat_load k2_compat_boot
```

On K2 Unlocked, set `config=/etc/k2-unlocked/fw_env.config` instead.

| Output | How to read it |
| --- | --- |
| `root=...` | The running root filesystem device. Compare it with the qualified layout for your printer. On the reference K2 Plus layout, `mmcblk0p6` is A and `mmcblk0p7` is B. |
| `boot_partition=bootA` and `root_partition=rootfsA` | A is the default. The corresponding B values mean B is the default. Stop if the two selectors disagree. |
| `k2_dev_origin=A` | The current K2 Unlocked trial started from default A. The boot command saved in `k2_compat_boot` also includes this marker when the developer handler is still installed. |
| `k2_compatibility=1` | The current boot is a compatibility check. Its report owns that trial's cleanup. |
| `0x5f` | A one-time request is armed. Let that request finish before trying another operation. |
| `0x0` | No RTC boot request is active. Check `boot_fastboot` separately. |
| `boot_fastboot=fastboot` and both helper variables undefined | The stock route is restored. An undefined-variable message from the last command is expected here. |
| `boot_fastboot=run k2_compat_load k2_compat_boot` | A saved handler is present. Read `k2_compat_boot` to distinguish the developer marker from the compatibility marker. The route name alone cannot identify the workflow. |

## Verify cleanup after a successful developer boot

1. On stock Creality, run the read-only checks above. Verify that the running
   slot is the default and the boot route is clean.
2. In the directory with the reviewed Developer Boot or assembled K2
   Unlocked package, run:

   ```sh
   python3 k2-install.py --boot-once
   ```

   This installs the package into the inactive slot and reboots. Keep the
   package and the installer's private UDISK state.
3. When SSH returns in K2 Unlocked, use the K2 Unlocked path for `config`
   and repeat the read-only checks. Expect the other running root, the
   `k2_dev_origin` marker, the original default pair, `0x0`, and
   `boot_fastboot=fastboot`. Both temporary helper variables should be
   undefined. The storage startup service should report that it cleared
   the consumed developer handler.
4. Reboot normally and verify that stock Creality returns on the original
   default slot. If cleanup warned or the temporary route is still present,
   save the readback and use the next procedure from stock.

## Verify cleanup when stock returns first

Use a controlled printer with a leftover developer handler and a journal
written by the updated installer. Confirm that stock is running in its
configured default slot, the RTC flag is `0x0`, and the saved handler's boot
arguments contain `k2_dev_origin=`. Keep the original developer state and
any compatibility backups.

On the printer, check that the installer recorded the boot changes:

```sh
python3 -c 'import json; p="/mnt/UDISK/.k2-unlocked-minimal-trial/boot-intent.json"; d=json.load(open(p)); print("target:", d.get("slot")); print("mode:", d.get("mode")); print("device-bound journal:", all(k in d for k in ("device_sha256", "armed", "restore")))'
```

Expect the inactive slot, `mode: developer`, and `device-bound journal: True`.
If the journal is missing or from an older installer, stop and keep the
boot settings for investigation. Automatic cleanup requires the new
journal.

Use a compatibility bundle containing this change. In its test directory,
run:

```sh
python3 kernel-test.py --start
```

At preflight, look for `Cleared a consumed developer boot handler.` The
checker should reach the risk-acknowledgment prompt. To validate cleanup
without starting a new compatibility trial, press **Ctrl+C** at that
prompt, then repeat the read-only checks. The default selectors should
match the starting values and the stock route should be restored.

If the checker reports an active or unrecognized request, keep its output
and the saved state. For a previous compatibility check, run
`python3 kernel-test.py --report` from that check's original folder after
stock returns. Use [Recovery](../user-guide/kernel-compatibility.md#recovery)
if stock doesn't return. Record the model, running and default slots, RTC
flag, and preflight or startup messages when reporting a failure.
