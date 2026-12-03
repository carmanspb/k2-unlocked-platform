# Compatibility check developer tools

These scripts support diagnosis and validation from a development host. For
the three scripts that build the downloadable bundle, see the
[compatibility build guide](../../docs/development/compatibility-build.md).
For the current shared kernel's config, compiled device trees, and ARM
selector, use the [shared kernel audit](../../kernel/tests/audit-shared-boot.py).

Most scripts show their inputs with `--help`. Running `screen-font.py`
regenerates the tracked header immediately. Keep stock firmware extracts,
device-derived fixtures, private profiles, and diagnostic output outside Git.
The stock bootloader audits require matching stock binaries and use modeled
hardware. The VM tests use disposable inputs.

## Kernel and bootloader audits

| Script | Use |
| --- | --- |
| [audit-boot-handoff.py](audit-boot-handoff.py) | Compare the stock bootloader's Android image parsing for a stock image and candidate. |
| [audit-bootm.py](audit-bootm.py) | Trace device-tree selection through the stock bootloader's `bootm` handoff. |
| [audit-final-jump.py](audit-final-jump.py) | Trace the stock bootloader's final ARM jump and the arguments it passes. |
| [audit-peripheral-drivers.py](audit-peripheral-drivers.py) | Check the compiled peripheral GPIO guards and panel initialization frames. |
| [audit-pwm-controller.py](audit-pwm-controller.py) | Exercise compiled K2 Plus PWM callbacks with synthetic registers. |
| [audit-restart-priority.py](audit-restart-priority.py) | Compare the watchdog probe's restart priority with the PSCI notifier. |
| [audit-rtc-probe.py](audit-rtc-probe.py) | Trace compiled RTC probe and time paths with modeled services. |
| [audit-shutdown-path.py](audit-shutdown-path.py) | Trace normal reboot dispatch with simulated blocking services. |
| [audit-stock-panel.py](audit-stock-panel.py) | Extract the RGB panel command stream from the pinned stock release in ARM emulation. |
| [audit-watchdog-boot.py](audit-watchdog-boot.py) | Check watchdog takeover at boot using synthetic registers. |
| [audit-watchdog-expiry.py](audit-watchdog-expiry.py) | Compare stock and candidate watchdog start sequences for the 16-second timeout. |
| [audit-watchdog-restart.py](audit-watchdog-restart.py) | Compare stock and candidate watchdog register writes during restart. |
| [check-emac-binding.py](check-emac-binding.py) | Validate the D1 external Ethernet PHY clock binding and check neighboring variants. |
| [check-stock-python.py](check-stock-python.py) | Run compatibility tests against Python extracted from official K2 Plus firmware. |

## Diagnostic builds and host helpers

| Script | Use |
| --- | --- |
| [build-iw.py](build-iw.py) | Build static ARM `iw` for diagnostic capability queries. |
| [build-wpa.py](build-wpa.py) | Build the static ARM WPA2 diagnostic supplicant. |
| [ethernet-peer.py](ethernet-peer.py) | Configure a temporary point-to-point peer on the wired development PC. Requires host root. |
| [minimal-private-profile.py](minimal-private-profile.py) | Prepare private Wi-Fi and SSH inputs for the minimal SSH profile. |
| [operator-diagnostic.py](operator-diagnostic.py) | Extract the pinned stock supplicant runtime for a private diagnostic build. |
| [operator-host.py](operator-host.py) | Observe the diagnostic USB serial gadget and send its RAM-only Wi-Fi profile. Requires an authorized connected printer. |
| [prepare-minimal-boot.py](prepare-minimal-boot.py) | Package the offline K2 Plus minimal SSH boot image for its supported slot layout. |
| [prepare-minimal-rootfs.py](prepare-minimal-rootfs.py) | Assemble the minimal trial rootfs and its matching modules. |
| [prepare-stock-bootstrap.py](prepare-stock-bootstrap.py) | Package diagnostic tools for the stock-kernel RAM bootstrap. |
| [screen-font.py](screen-font.py) | Regenerate the checked-in screen font header from the project font. |
| [slot-log.py](slot-log.py) | Prepare or recover the diagnostic tail log in local image files. |
| [wireless-diagnostic.py](wireless-diagnostic.py) | Prepare a private K2 Plus wireless diagnostic bundle from stock inputs. |

## VM and userspace smoke tests

| Script | Use |
| --- | --- |
| [smoke-appended-handoff.py](smoke-appended-handoff.py) | Boot a diagnostic image in QEMU and check that appended DTB arguments survive decompression. |
| [smoke-diagnostic.py](smoke-diagnostic.py) | Smoke-test diagnostic userspace in an ARM VM with no attached disks. |
| [smoke-handoff-address.py](smoke-handoff-address.py) | Exercise the image's header load addresses in QEMU and check the passed tree after startup. |
| [smoke-init-failure.py](smoke-init-failure.py) | Verify that diagnostic init failure panics without falling back to another init or shell. |
| [smoke-minimal-rootfs.py](smoke-minimal-rootfs.py) | Boot the minimal rootfs and check wireless module loading in an ARM VM. |
| [smoke-persistent.py](smoke-persistent.py) | Check that diagnostic logs survive an abrupt VM stop. |
| [smoke-root-isolation.py](smoke-root-isolation.py) | Verify that the minimal kernel rejects disallowed root devices and init paths on disposable disks. |
| [smoke-rtc-report.py](smoke-rtc-report.py) | Run the read-only RTC reporter under ARM BusyBox with synthetic sysfs. |
| [smoke-slot-log.py](smoke-slot-log.py) | Exercise diagnostic tail-log writes on a new disposable ARM VM disk. |
| [smoke-static-wpa.py](smoke-static-wpa.py) | Exercise the static ARM supplicant with synthetic files and no wireless driver. |
| [smoke-stock-addresses.py](smoke-stock-addresses.py) | Boot a same-size candidate at the stock load addresses in QEMU. |
| [smoke-stock-bootstrap.py](smoke-stock-bootstrap.py) | Exercise the stock-kernel diagnostic bootstrap in a disposable ARM VM. |
| [smoke-thermal-report.py](smoke-thermal-report.py) | Run the temperature reporter with synthetic sysfs. |
| [smoke-wireless-regulatory.py](smoke-wireless-regulatory.py) | Check the fixed regulatory queries with ARM BusyBox and a mock `iw`. |
| [smoke-wireless-report.py](smoke-wireless-report.py) | Run the ARM BusyBox wireless reporter with synthetic inputs. |
