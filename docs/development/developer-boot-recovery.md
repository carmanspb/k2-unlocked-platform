# Diagnose a leftover one-time boot request

Start here when preflight reports **Stock fastboot route is already
changed**, or K2 Unlocked warns that it couldn't clear a developer boot
handler. Use the printer's own partition labels and boot settings to
identify the running slot, the default slot, and the workflow that created
the request before choosing a recovery command.

## Direct-root boot arguments

The developer boot-once handler selects the candidate kernel and root filesystem
in memory, sets its matching `mmc_root`, and runs the qualified stock
`setargs_mmc` template and `boot_normal` command. It does not save the candidate
selectors. The saved default pair remains the return target after the one-time
request is consumed.

The MMC template leaves filesystem detection to Linux. The shared K2 boot image
appends `init=/sbin/init` after the inherited `init=/init`; Linux uses the last
`init=` value. The handler does not override init, filesystem type, or `rdinit`.
A missing initramfs entry can produce a nonfatal `rdinit` warning before Linux
mounts the installed root. Keep initramfs support for diagnostic and maintenance
images.

After developer boot confirmation runs, read the temporary startup report:

```sh
cat /run/k2-boot-once.json
```

The report checks the received root device, effective init, filesystem
autodetection, and origin marker. It also records the kernel release, running and
default slots, and whether handler cleanup succeeded.
`trial_confirmation_passed` requires both matching arguments and successful cleanup. It excludes the full command line,
serial numbers, and network identifiers. Copy the report before rebooting;
`/run` is temporary. A passing report checks startup consistency, not every stage
of a permanent boot or hardware recovery.

Recovery recognizes exact older developer handlers as well as the MMC handler.
The cleared RTC request, original environment digest, and recognized-route checks
still apply. Compatibility and maintenance paths keep their separate startup
arguments.

## Developer command reference

Use the K2 installer from the package directory. Use the compatibility
check directory for the stock environment configuration and the report.

**Read the request.** On stock Creality, run these commands from the compatibility
check directory:

```sh
config=bundle/fw_env.config
cat /sys/class/rtc/rtc0/device/flag
```

On K2 Unlocked firmware or Developer Boot using the shared standard kernel,
use the installed read-only RTC helper instead:

```sh
config=/etc/k2-unlocked/fw_env.config
python3 - <<'PYRTC'
import runpy
boot = runpy.run_path('/usr/libexec/k2-unlocked/boot-selection')
print(boot['read_rtc_flag']())
PYRTC
```

The helper reads the legacy flag if present. If absent, it reads the qualified
K2 Plus or K2 Pro RTC NVMEM flag without modifying the register bank. If the
flag cannot be validated, stop rather than attempting recovery.

The fallback reads RTC state only. It does not arm a trial or clear RTC registers.
Handler cleanup restores the verified boot environment entries after the request
reads clear. Creating a new `--boot-once` request still requires the legacy flag
interface; the installer checks it before writing either inactive payload.

On either system, read the saved U-Boot settings:

```sh
fw_printenv -c "$config" boot_partition root_partition boot_fastboot
fw_printenv -c "$config" k2_compat_load k2_compat_boot
```

The RTC flag tells you whether the request is armed. The boot handler
tells you the target. See [Read the boot state](#1-read-the-boot-state)
for how to interpret each value.

**Clear a consumed developer request.** From the K2 installer directory,
while running from the default slot with the RTC flag clear, run:

```sh
python3 k2-install.py --clear-boot-once
```

If the handler belongs to a compatibility check, use
`python3 kernel-test.py --report` from its original directory after stock
returns.

**Create a new developer request.** From the directory containing the
reviewed K2 Unlocked package, run:

```sh
python3 k2-install.py --boot-once
```

This writes and verifies the package in the inactive slot, arms a
one-time boot, and reboots. The default slot stays the same.

## 1. Read the boot state

Connect over SSH. On stock Creality, go to the compatibility check
directory and set:

```sh
config=bundle/fw_env.config
```

If you're running K2 Unlocked, use this instead:

```sh
config=/etc/k2-unlocked/fw_env.config
```

Read the RTC flag using the command for your firmware in [Developer command
reference](#developer-command-reference). Then read the running slot and saved
settings. If the selectors, partition labels, or RTC flag cannot be validated,
preserve the output and check the boot integration for that model before using
any recovery command:

```sh
tr ' ' '\n' </proc/cmdline | grep -E '^(root=|k2_dev_origin=|k2_compatibility=)'
grep -H -E '^PARTNAME=rootfs[AB]$' /sys/class/block/*/uevent
fw_printenv -c "$config" boot_partition root_partition boot_fastboot
fw_printenv -c "$config" k2_compat_load k2_compat_boot
```

- **Running slot**. Match the device in `root=` to the partition labels
  returned by `grep`. If you can't match it, stop and record the output.
- **Default slot**. `boot_partition` and `root_partition` should end in the
  same slot letter. If they disagree, stop.
- **Armed state**. Read the RTC flag together with the saved handler.
  The handler can remain after a reboot consumes the flag.
- **Target slot**. If `boot_fastboot` runs the two helpers, inspect both.
  For the MMC developer handler, read `boot_partition`, `root_partition`,
  and `mmc_root` in `k2_compat_load`. Older handlers load the image there
  and set `nand_root` in `k2_compat_boot`. Match the kernel and root targets
  using the partition labels above. If they disagree, stop and record the output.
- **Handler owner**. `k2_dev_origin=` identifies a developer trial and gives
  the slot it started from. It does not name the target. For example,
  `k2_dev_origin=A` and a load of `bootB` mean a trial from A into B.
  `k2_compatibility=1` identifies a compatibility trial.

| RTC flag | Saved route | Meaning |
| --- | --- | --- |
| `0x0` | `boot_fastboot=fastboot`, helper variables undefined | No active request or leftover handler. An undefined-variable message from the last command is expected. |
| `0x5f` | Recognized temporary handler | Request armed. The handler gives the target of the next trial boot. |
| `0x0` | Recognized temporary handler | Request no longer armed. The handler still shows the intended target, but the flag cannot tell you whether that slot actually booted. |
| Other value, or an armed flag without a recognized handler | Any | Stop and record the output. |

## 2. Choose the next action

| What you found | What to do |
| --- | --- |
| The RTC request is still armed | If reboot has started, wait for the trial and return to finish. If the tool stopped before rebooting, inspect its error and saved intent before proceeding. If stock does not return, follow [Recovery](../user-guide/kernel-compatibility.md#recovery). |
| Stock has returned after a compatibility trial | Run `python3 kernel-test.py --report` from that trial's original folder. The report restores the test slot and verifies it against the backup. |
| K2 Unlocked is running from the developer trial slot | Storage startup should clear the developer handler. If it warned or the handler remains, save the output and journal. Reboot normally to the original default, then inspect the state from stock. |
| Stock is running from the default, the RTC flag is clear, and a developer handler remains | Check the developer journal below. If it matches the trial, use the updated compatibility check to reconcile it. |
| The handler is unfamiliar, or the journal is missing or disagrees | Keep the original files and the readback. Investigate the mismatch before changing the environment. |

For a leftover developer handler, inspect the saved intent without
printing the recorded environment values:

```sh
python3 - <<'PY'
import json

with open('/mnt/UDISK/.k2-unlocked-minimal-trial/boot-intent.json') as journal:
    intent = json.load(journal)
print('Target slot:', intent.get('slot'))
print('Mode:', intent.get('mode'))
print('Device-bound journal:', all(key in intent for key in ('device_sha256', 'armed', 'restore')))
PY
```

Compare the journal with the live route:

- **Target slot** should match `k2_compat_load` and be opposite the
  configured default. A mismatch means you may have the wrong journal.
- **Mode** must be `developer` for this procedure. If the live route
  belongs to a compatibility trial, use that trial's `--report` instead.
- **Device-bound journal: True** means the expected fields are present.
  The cleanup still verifies the full journal against the printer and
  current environment before writing.
- **Device-bound journal: False**, or a missing file, means the installer
  didn't save the record required for automatic cleanup. Keep the boot
  readback and any original state, and use the recovery procedure for the
  installer version that created the request. Running a new setup cannot
  recreate the missing record.

From the updated K2 installer’s directory, while running from the default
slot with the RTC flag clear, run:

```sh
python3 k2-install.py --clear-boot-once
```

This clears a consumed developer handler without installing, switching, or
rebooting. It requires the original developer journal. A legacy journal can
be used if the installer verifies its saved baseline and exact route.
If the command refuses the state, keep its output and the journal.

## 3. Verify the result

Repeat the read-only commands. Expect the same default selectors,
`0x0`, and `boot_fastboot=fastboot`. The temporary helper variables
should be undefined. A successful cleanup leaves both slot images in
place. If an earlier compatibility trial had backed up the inactive
slot, its report must still verify restoration.

When sharing a failure, include the printer model, running and default
slots, RTC flag, handler marker, and exact error. See
[Hardware validation](kernel-validation.md) for planning a new trial.

## Create a new request or change the target

Clear the previous request before creating another one. From the
original tool’s directory, use the command that matches the handler:

| Existing handler | Cleanup command |
| --- | --- |
| Consumed developer trial, running from the default slot | `python3 k2-install.py --clear-boot-once` |
| Compatibility trial, after stock returns | `python3 kernel-test.py --report` |

Verify the cleanup using the read-only commands above. Then use one of
the commands below. A one-time request targets the slot opposite the
configured default.

| Goal | Command and effect |
| --- | --- |
| Try a K2 Unlocked package once | From the package folder, run `python3 k2-install.py --boot-once`. It writes and verifies the package in the inactive slot, saves the boot intent, arms the RTC request, and reboots. The default stays the same. |
| Run a compatibility trial | From the test folder on stock, run `python3 kernel-test.py --start`. After confirmation, it backs up the inactive slot, stages the test, arms the request, and reboots. Run `--report` after returning to stock. |
| Repeat a compatibility trial with the original backup | From stock, run `python3 kernel-test.py --report --keep-staged`, then `python3 kernel-test.py --start --reuse-staged`. This keeps the same trial target and original backup. Run plain `--report` after the last trial to restore the slot. |
| Change which slot is the permanent default | With the existing trial resolved, run `python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --opposite` to select the other slot as the default. This persists across reboots and does not arm a trial. |

The supported commands have no option to retarget an existing handler
or to arm a developer boot into an already installed slot without
rewriting the package. Changing a saved handler by hand would also leave
the recovery journal pointing at the previous request.
