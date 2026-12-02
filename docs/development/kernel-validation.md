# Planning and assessing a hardware trial

Use this guide to plan a physical trial after host and VM checks. It explains what to
prepare, which checks establish each capability, and how to verify return to the
original firmware.

Identify the exact kernel, device tree, rootfs, tool bundle, printer model/board and
existing firmware in your test record. Results apply to that combination. Compilation,
emulation, driver registration and complete hardware operation are different kinds of
evidence.

## Before a live trial

1. Run the [host checks and kernel build](kernel-build.md), then the matching [boot-layout checks](boot-layout-validation.md). Validate rootfs isolation and services with the [minimal-Linux VM checks](minimal-linux.md#local-arm-vm-checks) when testing an external root.
2. Compare device-tree bindings, clocks, voltages, pin ownership and peripheral wiring with the target board. Keep printer-controller services and actuator interfaces disabled for diagnostic profiles.
3. Qualify the stock one-time route and recovery method for the same printer. Kernel-only recovery cannot qualify a kernel/rootfs pair. Use the [stock control](stock-diagnostics.md) and [paired recovery control](../../compatibility-check/README.md#stock-only-paired-recovery-control) appropriate to the payload.
4. Through `kernel-test`, verify identity, factory partition geometry, image fit, mounted/held-device exclusions and independent backups of both inactive payloads for a paired trial. Preserve the original/default pair and normal slot selection.
5. Check ready/idle state, no print or motion and zero heater targets immediately before each live trial. The diagnostic sequence excludes homing, probing, extrusion, heating and printing.

All staging, trial selection, reporting, restoration and cleanup use the existing
`kernel-test` workflow. SSH may invoke that tool and perform read-only checks. Do not
substitute direct partition writes or boot commands. Preserve camera, network and USB
settings. A USB role change needs its own connection and restoration plan; it is not
part of the ordinary trial.

## Running the printer-side compatibility workflow

Prepare and qualify the bundle on the development host before handing it to a tester.
The installer and supported stock-Python requirements are described in [the kernel-test
reference](../../compatibility-check/README.md). A setup-only bundle contains no qualified
trial backend, so downloading it cannot enable a candidate boot. Model/release
qualification is part of bundle preparation.

Once a matching bundle is installed, run the following on the printer over SSH, from its
installed directory:

```sh
./kernel-test --info
./kernel-test --baseline
./kernel-test --verify-baseline
./kernel-test --start
# Reconnect after the original firmware returns:
./kernel-test --report
```

The baseline commands record and compare a private stock inventory. They do not stage a
candidate or change boot settings. `--start` verifies the package and printer, displays
a risk/privacy warning, and records acceptance before staging. It backs up and checks
inactive payloads, verifies the staged readback and arms the qualified one-time boot.
The original/default pair and factory layout remain unchanged. A running A slot is not
by itself proof that shared storage is isolated; the candidate also needs the root and
write restrictions described above.

During the candidate boot, bounded checks and logs run without printer motion, homing,
probing, motor enabling or heating commands. The tool attempts to save final evidence
and return after completed checks or its independent deadline. An early crash or a
failed restart can still need a power cycle. Read the displayed recovery limit before
starting and keep the [recovery procedure](../recovery/kernel-test.md) available on the
development PC. No USB cable or direct Ethernet peer is required for the regular
workflow.

### Risks, privacy and results

A trial writes inactive storage and initializes real hardware. Power loss, incorrect
wiring descriptions, bad driver behaviour or an incomplete recovery path can leave the
printer unavailable or damage data/hardware. The guards reduce specific risks; they do
not make a candidate safe merely because it built. Recovery is not guaranteed, and
missing early logs cannot distinguish the cause.

The acceptance record identifies the printer by full serial number and MAC.
Reports/issue ZIPs retain those identifiers. The allowlisted inventory excludes Wi-Fi
passwords, Creality account data/tokens and SSH credentials. Private provisioning inputs
and recovery backups stay outside report archives. Review any report before sharing it.

A pass applies to the bundle's completed checks on the tested model. A failed check has
observed contrary evidence; an inconclusive check lacks required evidence. For example,
an enumerated camera is not a capture pass, a saved reboot request is not an observed
automatic return, and software regulator readbacks are not physical voltage
measurements. Report a missing Ethernet peer as traffic not tested, rather than
inventing a connectivity result.

## Model-specific qualification

Use the same check/report framework across models, but qualify each model's payload and
recovery route independently. Shared kernel code does not establish matching panel
wiring, radio firmware, partition geometry or bootloader behavior. The paired backend
accepts only the qualified A-default K2 Plus layout; Pro kernel builds do not enable Pro
installation through that backend. Base K2 is outside the build targets.

For another model or board revision, first inspect its official firmware and allowlisted
stock inventory. Compare device trees, partition labels/sizes, normal selectors,
one-time request handling and protected storage. Qualify stock-only restoration and the
original-slot return route before testing a candidate. Another printer's identity or an
earlier candidate's hardware results cannot establish that match. Unknown critical
differences block staging.

Creality documents the same normal USB `.img` upgrade/downgrade and online-update steps
for [K2 Pro, K2 Plus and
K2](https://www.creality.com/blog/k2-series-cfs-firmware-upgrade-guide). Its
[Pro-specific
guide](https://store.creality.com/blogs/tutorial/k2-pro-cfs-firmware-upgrade-guide)
requires firmware matching the exact model. These user procedures do not specify our
one-time boot commands, inactive-slot geometry or power-cycle fallback. Verify those
independently; a normal USB update is different from mainboard-level recovery.

## Acceptance criteria

| Area | Required checks | Limits |
| --- | --- | --- |
| Boot and isolation | Expected kernel, unique diagnostic init, correct read-only root, required mounts and protected storage | A boot does not qualify every enabled peripheral |
| Memory layout | Exact load addresses, FDT selection and decompression bounds; preserved coprocessor reservations | QEMU does not execute the stock bootloader or secure monitor |
| Wi-Fi and SSH | Stock MAC, separate global/radio regulatory readbacks before and after DHCP, completed authentication, DHCP, pinned SSH host key, authenticated login and bounded bidirectional traffic | A single network does not qualify other bands, security modes, reconnects or sustained traffic |
| Display and touch | Stock-matched panel wiring/timing, clear loading-stage messages, one explicit colour/target sequence, physical taps and no blinking cursor | Framebuffer readback and virtual input events cannot establish optical output, orientation or physical touch behavior; require operator confirmation |
| Camera and USB | Correct chamber/secondary device mapping, enumeration, advertised formats, negotiated dimensions and bounded capture; release the device afterward | Secondary-camera capture does not qualify the chamber camera; enumeration does not qualify sustained streaming or hubs |
| Ethernet inventory | Read controller/driver presence and available link/carrier state without changing interface settings | No cable or configured peer is required. Record an absent link or unavailable carrier readback without claiming a traffic pass |
| Ethernet traffic (optional developer check) | With an explicitly configured peer, verify link and bounded bidirectional transfers, then restore temporary settings | Without a suitable peer, report traffic as not tested; inventory alone does not establish connectivity |
| CPU and thermal | SMP/timer checks, plausible sensor data, reviewed frequency/voltage policy and separate supervised load/cooling tests | Idle readings do not establish accuracy, thermal trips or performance |
| RTC | Compatible epoch, short counter progression and preserved one-time storage | Registration does not establish retention, alarm/setter behavior or absolute accuracy |
| Return and restoration | Independent bounded return, new original-firmware boot, cleared one-time state, all original payload hashes, factory layout and complete logical environment restored | A reboot-intent marker alone does not prove automatic return |
| Stock health | Ready/idle state, zero heater targets, required stock processes, original network identity and camera/USB configuration | Process presence does not establish cloud video playback |

Controller communication and any later motion, heater, probe, CFS or printing tests
require a separate supervised plan. Follow component ownership for printer-control
changes.

## Finish and report

Run `./kernel-test --report` after automatic return, or `--report --manual-recovery`
after an actual power-cycle fallback. Follow the [recovery
guide](../recovery/kernel-test.md) if SSH does not return within the tool's displayed
deadline. Missing or truncated evidence is inconclusive. Retain backups until
restoration is verified.

Record outcomes and unqualified capabilities in the PR or release record. Separate
source review, host tests, emulation and physical observations. Keep raw logs, firmware
inputs, credentials, device identifiers and backups private and outside Git; publish
only relevant sanitized evidence under the shared privacy policy. Reference guides
describe how to perform and assess checks, rather than keeping a history of individual
runs.
