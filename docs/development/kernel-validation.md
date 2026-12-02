# Validate a kernel on hardware

Maintainers use this checklist to qualify one exact image and recovery route.
Obtain authorization for the physical trial before using the printer.

## Before a live trial

1. Build the candidate and run the host suite and
   [boot layout checks](boot-layout-validation.md).
2. Record the exact kernel, matching modules, and filesystem hashes.
3. Verify the printer is idle and heater targets are zero. Read the
   [recovery procedure](../recovery/kernel-test.md) and arrange physical
   access to power.
4. Confirm that the stock route matches the qualification record. Check the
   original boot selection, factory partition geometry, inactive target
   mounts, and one-time request state before staging.

## Model-specific qualification

The shared image targets K2 Plus and K2 Pro. Record model and stock boot
inputs for each board and verify the route for the exact candidate pair.
For release qualification, observe the candidate boot, consumption of the temporary
request, and return to the original firmware for each intended model.

## Acceptance criteria

| Area | Evidence |
| --- | --- |
| Boot | The expected kernel, model-specific tree, and trial filesystem start. |
| Isolation | The normal selections and protected payloads remain intact. Printer applications and motion controls remain unused. |
| Return | The temporary request is consumed. Stock firmware starts and the expected services return. |
| Restoration | The report verifies restored inactive payloads and normal boot settings before backup cleanup. |
| Report | Logs are bounded. Missing evidence remains inconclusive. A manual power cycle is recorded separately. |

## Record the result

Keep raw evidence, printer identity, and backups outside Git. Record the
verified model, image digest, trial route, and outcome in the relevant PR or
release record. Host and emulated results cover only the conditions they
exercise. Treat physical behavior as a separate qualification.
