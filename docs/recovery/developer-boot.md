# Return from the developer boot

1. While connected to developer Slot B, confirm that `/proc/cmdline` selects
   `root=/dev/mmcblk0p7`. Run `/sbin/reboot`. The one-time request should
   already have been consumed, so the default boot should select Creality Slot A.
2. If B hangs and cannot reboot, power-cycle the printer. This is a fallback
   after the one-time request has been consumed. Recovery is not guaranteed.
3. Reconnect on stock A and check that `/proc/cmdline` selects
   `root=/dev/mmcblk0p6`. From the same private bundle directory, run
   `python3 bootstrap.py --cleanup-on-a`. This restores the original temporary
   boot-handler values after verifying the original A payloads. It leaves the
   developer image in B.

If still on A and cancelling an armed request before the first reboot, run
`python3 bootstrap.py --cancel-on-a`. After it confirms the request now routes
to A, run `/sbin/reboot` and complete step 3.

If the bootstrap stops during staging, keep its journal and keep B unused.
If the printer fails to return to A, stop and use the qualified stock recovery
procedure for that printer. Preserve the journal for diagnosis.
