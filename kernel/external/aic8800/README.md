# AIC8800 SDIO modules for K2 Pro

These experimental modules target the prepared Linux 6.18.66 ARMv7 build.
The release build packages both drivers as loadable modules.
Use an object directory from a completed [kernel build](../../../docs/development/kernel-build.md)
with its original `Module.symvers` and configuration.

From the platform repository, with `KERNEL_BUILD` set to the absolute kernel
object directory, run

```sh
git clone --filter=blob:none --sparse https://github.com/radxa-pkg/aic8800.git /tmp/k2-aic-source
git -C /tmp/k2-aic-source sparse-checkout set src/SDIO/driver_fw/driver/aic8800
kernel/external/aic8800/build.sh /tmp/k2-aic-source "$KERNEL_BUILD" kernel/artifacts/aic8800
```

The script extracts the pinned Git tree and applies the local API and device ID
patch. The driver requests firmware through Linux. No calibration files, radio
firmware or Bluetooth modules are included. The primary SDIO IDs are `c8a1:c08d` (DC) and `c8a1:0082` (D80).
The BSP also matches their respective function-two IDs `c8a1:c18d` and
`c8a1:0182` with the WLAN function class.
The Broadcom radio uses its existing separate module.

For an integrated development build, pass `--aic-source /tmp/k2-aic-source`
to the standard shared kernel builder. This packages the two external
modules alongside the existing drivers and runs depmod. The installer and
k2-network must also include the AIC bundle support.

Before release, verify the SDIO function IDs on a Pro, stage
the matching stock firmware and board calibration, and test driver binding,
regulatory settings, MAC preservation, association, gateway access and recovery.
The stock 5.4.61 modules cannot be used with the new kernel.
