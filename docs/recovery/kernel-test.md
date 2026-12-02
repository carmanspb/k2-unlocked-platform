# Recover after the K2 kernel compatibility check

Use this procedure if your printer does not return to stock Creality firmware
after the check or if reporting stops before restoration is verified. Keep the original
installed test directory and its backups.

## Return to the original firmware

1. Wait for the full recovery period displayed before the trial.
2. If SSH is still unavailable, turn the printer off, wait 10 to 15 seconds,
   and turn it on. The original firmware should start if the one-time request
   was consumed and the normal boot route is healthy.
3. After the original firmware is running, reconnect over SSH and report
   the manual recovery.

   ```sh
   cd /mnt/UDISK/k2-unlocked/kernel-test
   ./kernel-test --report --manual-recovery
   ```

   If the original firmware returned on its own, run `./kernel-test --report`.

4. Confirm that the report verifies restoration. If reporting stops, run the
   same report command again from the same directory. Keep its backups until
   restoration is verified.

## If the original firmware still will not start

If stock firmware still cannot boot after a power cycle, stock SSH and
the report command are unavailable. Recovery may require reflashing stock
firmware from a computer over the board's USB service connection.

- **K2 Plus:** Use the model-specific recovery image and instructions from the
  [official Creality K2 Plus firmware flashing procedure](https://wiki.creality.com/en/k2-flagship-series/k2-plus/firmware-flashing).
- **K2 Pro:** Ask Creality Support for the recovery procedure and image for
  your model. The linked flashing procedure is for the K2 Plus.

Firmware flashing can erase printer data. Keep any accessible backups.
You can report your model, the release tag, and the last message or screen
you saw through the
[K2 Unlocked issue tracker](https://github.com/carmanspb/k2-unlocked/issues/new/choose).
Review any issue archive before sharing.
