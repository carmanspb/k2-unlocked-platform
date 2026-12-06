# Diagnose a leftover one-time boot request

Start here when preflight reports **Stock fastboot route is already
changed**, or K2 Unlocked warns that it couldn't clear a developer boot
handler. Identify the running slot, the default slot, and the workflow
that created the request before choosing a recovery command.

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

Read the current state:

```sh
tr ' ' '\n' </proc/cmdline | grep -E '^(root=|k2_dev_origin=|k2_compatibility=)'
grep -H -E '^PARTNAME=rootfs[AB]$' /sys/class/block/*/uevent
cat /sys/class/rtc/rtc0/device/flag
fw_printenv -c "$config" boot_partition root_partition boot_fastboot
fw_printenv -c "$config" k2_compat_boot
```

- **Running slot**. Match the device in `root=` to the partition labels
  returned by `grep`. If you can't match it, stop and record the output.
- **Default slot**. `boot_partition` and `root_partition` should end in the
  same slot letter. If they disagree, stop.
- **One-time request**. `0x5f` means the request is still armed. `0x0` means
  no request is armed. A saved handler can remain after the flag clears.
- **Handler owner**. `k2_dev_origin=` identifies a developer trial.
  `k2_compatibility=1` identifies a compatibility trial. Look for these in
  the running boot arguments and in the saved `k2_compat_boot` command.
  `boot_fastboot=fastboot` with the helper undefined is the stock route.

## 2. Choose the next action

| What you found | What to do |
| --- | --- |
| The RTC request is still armed | Wait for the request to finish. If stock doesn't return, follow [Recovery](../user-guide/kernel-compatibility.md#recovery). |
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

Expect the slot opposite the default, `Mode: developer`, and
`Device-bound journal: True`. The helper also compares the journal's
device identity and saved settings with the live environment.

From the updated compatibility check's directory, run:

```sh
python3 kernel-test.py --start
```

Look for `Cleared a consumed developer boot handler.` If you're only
recovering the route, press **Ctrl+C** at the confirmation prompt. If
preflight stops before that message, preserve its output and the journal.

## 3. Verify the result

Repeat the read-only commands. Expect the same default selectors,
`0x0`, and `boot_fastboot=fastboot`. The temporary helper variables
should be undefined. A successful cleanup leaves both slot images in
place. If an earlier compatibility trial had backed up the inactive
slot, its report must still verify restoration.

When sharing a failure, include the printer model, running and default
slots, RTC flag, handler marker, and exact error. See
[Hardware validation](kernel-validation.md) for planning a new trial.
