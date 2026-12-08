# Known boot warnings and rationale

Use this reference when reviewing a K2 Unlocked boot log. It explains which
messages are accepted under specific conditions, why the implementation keeps
them, and which symptoms require investigation. It is not a blanket list of
errors to ignore or a record of individual printer tests.

Match the message to the exact kernel, rootfs, board, and boot route. See the
[boot lifecycle](../architecture/boot-lifecycle.md) for startup behavior and
[hardware validation](../development/kernel-validation.md) for acceptance criteria.

| Message | Decision |
| --- | --- |
| Missing `rdinit` entry during direct-root startup | Keep initramfs support; accept the warning only when startup continues to the intended root and init |
| Missing Goodix external configuration | Retain the controller configuration when touch operation is correct |
| Deprecated static GPIO base | Retain numbering compatibility; migrate consumers before changing allocation |
| Missing model-specific Broadcom firmware name | Accept only when the qualified generic firmware loads and the radio initializes |
| Missing Wi-Fi `clm_blob` or `txcap_blob` | Retain qualified firmware; treat channel or radio limitations as unresolved capability questions |
| Missing sysctl paths | Addressed by the Platform kernel/configuration policy; investigate recurrence |

## Missing early RAM filesystem entry

Example:

```text
check access for rdinit=/init failed: -2, ignoring
```

Creality can supply `rdinit=/rdinit`; older trial handlers supplied `/init`.
`rdinit` selects a program in the initial RAM filesystem. On a direct-root boot
without that program, Linux reports the missing entry and proceeds to mount the
real root. The shared K2 image supplies `init=/sbin/init` for the installed system.

**Decision:** Keep `CONFIG_BLK_DEV_INITRD` enabled for diagnostic and maintenance
images. Do not disable that capability merely to silence a direct-root warning.
Removing `rdinit=` alone can still leave Linux checking its default `/init`.

**Accept when:** Linux mounts the intended root and starts the intended init.
**Investigate when:** The image is meant to run an initramfs entry, the root
cannot mount, init fails, or startup stops. This decision does not excuse a
missing entry in a maintenance image that needs it.

## Missing Goodix external configuration

Example:

```text
Goodix-TS 0-0014: Direct firmware load for goodix_911_cfg.bin failed with error -2
```

The Goodix driver can request an external configuration file and read the
configuration already held by the touchscreen controller. The Linux driver is
built into the standard kernel; the missing `.bin` is configuration data,
not a missing driver.

**Decision:** Retain the controller configuration while touch behavior is
correct. Do not install an unqualified configuration or rewrite the controller
just to remove this message.

**Accept when:** The controller initializes, its input device registers, and
coordinate range, orientation, and taps behave correctly.
**Investigate when:** Initialization fails, configuration is invalid, or touches
are missing, displaced, or unreliable. Enumeration alone does not verify taps.

## Deprecated static GPIO numbering

Example:

```text
Static allocation of GPIO base is deprecated, use dynamic allocation.
```

The Sunxi pin controller uses a fixed GPIO base. Integrations that depend on
Creality-compatible global GPIO numbers can be affected if allocation becomes
dynamic. Dynamic allocation does not move physical pins; it can change the
numbers used to address them through older interfaces.

**Decision:** Retain fixed numbering until affected configurations and consumers
have a coordinated migration to stable controller/line references. A deprecation
message alone is not a reason to change the addressing contract.

**Accept when:** The expected controller and line mapping is preserved.
**Investigate when:** A consumer cannot resolve its line, a mapping changes,
or GPIO registration or ownership fails. Do not probe actuator GPIOs to
investigate this warning during a read-only kernel trial.

## Model-specific Wi-Fi firmware lookup

Example for K2 Plus:

```text
Direct firmware load for brcm/brcmfmac43456-sdio.creality,k2plus.bin failed with error -2
```

The driver can try a board-specific filename before a generic one. A failed
first lookup does not establish that the final firmware load failed.

**Decision:** Keep the qualified generic firmware fallback. Do not add a
replacement or alias solely to hide an unsuccessful lookup.

**Accept when:** A subsequent load succeeds, the expected radio initializes,
and association works on the intended network.
**Investigate when:** No fallback loads, the firmware crashes, or the interface
cannot initialize or associate. Missing all usable firmware is a real failure.

## Missing Wi-Fi regulatory or transmission data

Examples:

```text
no clm_blob available (err=-2), device may have limited channels available
no txcap_blob available (err=-2)
```

These are separate data files from the main firmware and board NVRAM. The radio
can initialize without them, but that does not prove complete channel, band, or
transmission capability. A disabled channel alone does not prove a missing-blob
fault; the active country settings and driver/firmware rules also matter.

**Decision:** Retain the qualified firmware and board calibration. Do not import
arbitrary blobs from another device. Investigate compatible data and any required
network capability before changing the package. These messages are not accepted
as proof that Wi-Fi is fully qualified.

**Investigate when:** The intended network or band is unavailable, association
is unreliable, or behavior differs from stock under comparable conditions.
Record the firmware identity, driver messages, and relevant channel capability;
exclude Wi-Fi credentials and printer identifiers from shared evidence. See
[networking configuration](../development/platform-networking.md).

## Unsupported sysctl paths

Earlier mismatches included missing `tcp_syncookies`, IPv6 settings, and
`kernel/unprivileged_bpf_disabled` paths under `/proc/sys`.

**Decision:** Address the kernel/userspace mismatch rather than suppress sysctl
errors. The standard kernel enables SYN cookies and IPv6. The Platform base
provides its own `/etc/sysctl.d/00-alpine.conf`, retaining the corresponding
hardening settings and omitting the unsupported BPF-syscall setting.
`CONFIG_BPF_SYSCALL` remains disabled.

**Investigate recurrence:** Check the running kernel, installed Platform profile,
and the file naming the unsupported key. A restricted diagnostic kernel is not
the standard installed-system profile. Additional sysctl files are not silenced
by the Platform override. See the [sysctl policy](../development/platform-networking.md#boot-sysctl-policy).

## Reviewing an unfamiliar message

A similar filename, device address, or error code is not enough to classify a
warning. Check the subsequent initialization result and the feature it affects.
Kernel panics, failed root mounts, failed init execution, repeated I/O failures,
and regulator or thermal faults are not covered by the accepted cases above.

Keep validation results in the PR or release record. Update this reference when
the implementation decision changes; do not turn it into a boot-log archive.
