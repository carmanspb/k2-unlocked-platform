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

Keep the test directory and backups. Avoid reinstalling over the test,
erasing partitions, or copying another printer's data. Report your model,
the release tag, and the last message or screen you saw through the
[K2 Unlocked issue tracker](https://github.com/carmanspb/k2-unlocked/issues/new/choose).
Review any issue archive before sharing. A printer that cannot reach its
normal boot route needs model-specific recovery.
