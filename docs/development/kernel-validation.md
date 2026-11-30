# Kernel and hardware validation

Validate the exact kernel, device tree, rootfs and tool bundle that will be installed. Record the printer model/board, stock firmware, profile and artifact versions in the PR or release record. A result applies only to that combination. Compilation, emulation, driver registration and full hardware operation establish different things.

## Before a live trial

1. Run the [host checks and kernel build](kernel-build.md), then the matching [boot-layout checks](boot-layout-validation.md). Validate rootfs isolation and services with the [minimal-Linux VM checks](minimal-linux.md#local-arm-vm-checks) when testing an external root.
2. Compare device-tree bindings, clocks, voltages, pin ownership and peripheral wiring with the target board. Keep printer-controller services and actuator interfaces disabled for diagnostic profiles.
3. Qualify the stock one-time route and recovery method for the same printer. Kernel-only recovery cannot qualify a kernel/rootfs pair. Use the [stock control](stock-diagnostics.md) and [paired recovery control](../../tools/kernel-test/README.md#stock-only-paired-recovery-control) appropriate to the payload.
4. Through `kernel-test`, verify identity, factory partition geometry, image fit, mounted/held-device exclusions and independent backups of both inactive payloads for a paired trial. Preserve the original/default pair and normal slot selection.
5. Require ready/idle state, no print or motion and zero heater targets immediately before each live trial. Never command homing, probing, extrusion, heating or printing as part of these diagnostics.

All staging, trial selection, reporting, restoration and cleanup use the existing `kernel-test` workflow. SSH may invoke that tool and perform read-only checks. Do not substitute direct partition writes or boot commands. Preserve camera, network and USB settings; changing a USB role requires separate authorization.

## Model-specific qualification

Use the same check/report framework across models, but qualify each model's
payload and recovery route independently. Shared kernel code does not establish
matching panel wiring, radio firmware, partition geometry or bootloader behavior.
The paired backend accepts only the qualified A-default K2 Plus layout; Pro
kernel builds do not enable Pro installation through that backend. Base K2 is
outside the build targets.

For another model or board revision, first inspect its official firmware and
allowlisted stock inventory. Compare device trees, partition labels/sizes,
normal selectors, one-time request handling and protected storage. Qualify
stock-only restoration and the original-slot return route before testing a
candidate. Never copy another printer's identity or relabel an earlier
candidate's hardware results. Unknown critical differences must block staging.

Creality documents the same normal USB `.img` upgrade/downgrade and online-update
steps for [K2 Pro, K2 Plus and K2](https://www.creality.com/blog/k2-series-cfs-firmware-upgrade-guide).
Its [Pro-specific guide](https://store.creality.com/blogs/tutorial/k2-pro-cfs-firmware-upgrade-guide)
requires firmware matching the exact model. These user procedures do not
specify our one-time boot commands, inactive-slot geometry or power-cycle
fallback. Verify those independently; a normal USB update is different from
mainboard-level recovery.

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
| CPU and thermal | SMP/timer checks, plausible sensor data, reviewed frequency/voltage policy and separately authorized load/cooling tests | Idle readings do not establish accuracy, thermal trips or performance |
| RTC | Compatible epoch, short counter progression and preserved one-time storage | Registration does not establish retention, alarm/setter behavior or absolute accuracy |
| Return and restoration | Independent bounded return, new original-firmware boot, cleared one-time state, all original payload hashes, factory layout and complete logical environment restored | A reboot-intent marker alone does not prove automatic return |
| Stock health | Ready/idle state, zero heater targets, required stock processes, original network identity and camera/USB configuration | Process presence does not establish cloud video playback |

Controller communication and any later motion, heater, probe, CFS or printing tests require a separate supervised plan. Follow component ownership for printer-control changes.

## Finish and report

Run `./kernel-test --report` after automatic return, or `--report --manual-recovery` after an actual power-cycle fallback. Follow the [recovery guide](../recovery/kernel-test.md) if SSH does not return within the tool's displayed deadline. Missing or truncated evidence is inconclusive. Retain backups until restoration is verified.

Record outcomes and unqualified capabilities in the PR or release record. Separate source review, host tests, emulation and physical observations. Keep raw logs, firmware inputs, credentials, device identifiers and backups private and outside Git; publish only relevant sanitized evidence under the shared privacy policy. Reference guides describe how to perform and assess checks, rather than keeping a history of individual runs.
