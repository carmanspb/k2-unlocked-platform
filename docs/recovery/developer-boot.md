# Return from the developer boot

1. While connected to the candidate, confirm that `/proc/cmdline` selects
   its root device from the previously reviewed inventory. Run `/sbin/reboot`.
   The one-time request should already have been consumed, so the default boot
   should select the confirmed firmware. Allow up to five minutes for stock
   Wi-Fi and authenticated SSH to return before using the power-cycle fallback.
2. If the candidate hangs and cannot reboot, power-cycle the printer. Use this
   fallback after the one-time request has been consumed. Recovery is not guaranteed.
3. Reconnect to the confirmed firmware and check that the running root matches
   the confirmed slot in the inventory. From the same private bundle directory,
   run `python3 bootstrap.py --cleanup-on-confirmed`. This verifies the confirmed
   payloads and restores the temporary boot handlers. The inactive slot retains
   the developer image.

If still on confirmed firmware and cancelling an armed request before the first
reboot, run `python3 bootstrap.py --cancel-on-confirmed`. After it confirms the
request now routes to the confirmed slot, run `/sbin/reboot` and complete step 3.

Keep the journal if staging stops or confirmed firmware fails to boot. Leave
the candidate unused and use the qualified recovery procedure for that printer.
