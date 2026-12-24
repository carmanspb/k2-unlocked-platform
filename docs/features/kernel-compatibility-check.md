# Kernel compatibility-check features

The compatibility check helps identify kernel startup and basic hardware problems on your K2 Plus or K2 Pro before installing K2 Unlocked. It tests the selected kernel on the printer itself and produces a readable result with supporting logs.

## Checks before making changes

The tool checks the printer model, stock boot setup, downloaded files, and available firmware slots before staging a test. Unsupported setups are refused before writing the test payloads.

## Temporary boot with the original firmware preserved

The check uses the inactive firmware slot and requests a single test boot. The firmware you started from stays in place and remains the saved default. Either A or B can be the starting slot.

The partition layout, bootloader itself, and factory identity storage remain intact. If the test hangs, a power cycle should return to the original firmware when the temporary request has been consumed and the normal boot path is healthy.

## Backup and verified restoration

Before staging, the tool backs up the inactive slot's kernel and root filesystem. It reads back the test writes to verify them. After the original firmware returns, reporting restores the backed-up contents and checks the restoration before removing recovery files.

## Limited writes during the test

The test uses a RAM workspace and a read-only test filesystem. Shared printer storage is checked read-only, with journal replay disabled. Motors and heaters remain inactive.

Staging still writes to the inactive firmware slot; this is not a memory-only test.

## Startup and hardware checks

The check verifies the running kernel, selected hardware description, test filesystem, and read-only access to printer storage. It also records available CPU cores, visible memory, and startup messages to help explain failures.

## Touchscreen verification

The display presents five targets for you to tap. This checks touch input on the physical printer. If you skip the targets, the test continues after five minutes and reports touch input as unverified.

## Clear results tied to the tested kernel

The report identifies the kernel version and shows which checks passed, failed, or could not be verified. An overall result distinguishes a completed pass from a failure or inconclusive test.

A pass covers the checks performed. It does not certify printing, motion, heating, camera capture, every accessory, or the complete installed firmware.

## Downloadable diagnostic report

Every completed check saves a results ZIP with a short summary, individual results, and available startup logs. You can keep it for reference or attach it to a support issue. Reports are not uploaded automatically.

The report includes the printer's serial number, MAC address, and risk acknowledgment. It is designed not to collect Wi-Fi passwords, Creality account credentials, or account tokens. Review the archive before sharing it.

## Cleanup after recovery

Once restoration is verified and the report is saved, the tool removes downloaded images, backups, and temporary recovery state. It leaves the launcher and reports for you to keep or delete. Incomplete recovery retains its files so cleanup does not remove a needed backup.

## Risk remains

These protections reduce risk, but recovery is not guaranteed. The check writes to printer storage and runs a kernel on real hardware; failures can cause data loss, prevent startup, or damage hardware. The [compatibility check guide](https://k2unlocked.org/kernel-compatibility.html) contains the risk notice, instructions, and recovery steps.
