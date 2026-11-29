# Kernel and hardware validation

Validate the exact kernel, device tree, rootfs and tool bundle that will be installed. Record the printer model/board, stock firmware, profile and artifact versions in the PR or release record. A result applies only to that combination. Compilation, emulation, driver registration and full hardware operation establish different things.

## Before a live trial

1. Run the [host checks and kernel build](kernel-build.md), then the matching [boot-layout checks](boot-layout-validation.md). Validate rootfs isolation and services with the [minimal-Linux VM checks](minimal-linux.md#local-arm-vm-checks) when testing an external root.
2. Compare device-tree bindings, clocks, voltages, pin ownership and peripheral wiring with the target board. Keep printer-controller services and actuator interfaces disabled for diagnostic profiles.
3. Qualify the stock one-time route and recovery method for the same printer. Kernel-only recovery cannot qualify a kernel/rootfs pair. Use the [stock control](stock-diagnostics.md) and [paired recovery control](../../tools/kernel-test/README.md#stock-only-paired-recovery-control) appropriate to the payload.
4. Through `kernel-test`, verify identity, factory partition geometry, image fit, mounted/held-device exclusions and independent backups of both inactive payloads for a paired trial. Preserve the original/default pair and normal slot selection.
5. Require ready/idle state, no print or motion and zero heater targets immediately before each live trial. Never command homing, probing, extrusion, heating or printing as part of these diagnostics.

All staging, trial selection, reporting, restoration and cleanup use the existing `kernel-test` workflow. SSH may invoke that tool and perform read-only checks. Do not substitute direct partition writes or boot commands. Preserve camera, network and USB settings; changing a USB role requires separate authorization.

## Acceptance criteria

| Area | Required checks | Limits |
| --- | --- | --- |
| Boot and isolation | Expected kernel, unique diagnostic init, correct read-only root, required mounts and protected storage | A boot does not qualify every enabled peripheral |
| Memory layout | Exact load addresses, FDT selection and decompression bounds; preserved coprocessor reservations | QEMU does not execute the stock bootloader or secure monitor |
| Wi-Fi and SSH | Stock MAC, separate global/radio regulatory readbacks before and after DHCP, completed authentication, DHCP, pinned SSH host key, authenticated login and bounded bidirectional traffic | A single network does not qualify other bands, security modes, reconnects or sustained traffic |
| Display and touch | Stock-matched panel wiring/timing, visible output and physical target taps with orientation checks | Framebuffer readback and virtual input events cannot establish optical output or physical touch behavior |
| Camera and USB | Correct chamber/secondary device mapping, enumeration, advertised formats, negotiated dimensions and bounded capture; release the device afterward | Secondary-camera capture does not qualify the chamber camera; enumeration does not qualify sustained streaming or hubs |
| Ethernet | PHY/link plus bounded packet transfer with temporary settings | Registration alone does not establish connectivity; restore saved network settings |
| CPU and thermal | SMP/timer checks, plausible sensor data, reviewed frequency/voltage policy and separately authorized load/cooling tests | Idle readings do not establish accuracy, thermal trips or performance |
| RTC | Compatible epoch, short counter progression and preserved one-time storage | Registration does not establish retention, alarm/setter behavior or absolute accuracy |
| Return and restoration | Independent bounded return, new original-firmware boot, cleared one-time state, all original payload hashes, factory layout and complete logical environment restored | A reboot-intent marker alone does not prove automatic return |
| Stock health | Ready/idle state, zero heater targets, required stock processes, original network identity and camera/USB configuration | Process presence does not establish cloud video playback |

Controller communication and any later motion, heater, probe, CFS or printing tests require a separate supervised plan. Follow component ownership for printer-control changes.

## Finish and report

Run `./kernel-test --report` after automatic return, or `--report --manual-recovery` after an actual power-cycle fallback. Follow the [recovery guide](../recovery/kernel-test.md) if SSH does not return within the tool's displayed deadline. Missing or truncated evidence is inconclusive. Retain backups until restoration is verified.

Record outcomes and unqualified capabilities in the PR or release record. Separate source review, host tests, emulation and physical observations. Keep raw logs, firmware inputs, credentials, device identifiers and backups private and outside Git; publish only relevant sanitized evidence under the shared privacy policy. Reference guides describe how to perform and assess checks, rather than keeping a history of individual runs.
