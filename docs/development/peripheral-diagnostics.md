# Display, input and camera diagnostic batch

This opt-in batch targets the K2 Plus with the runtime-selected `gc9503cv_ue_480_800` RGB panel. It is a diagnostic build, not a full printer firmware profile. Printer-controller UARTs and applications stay disabled.

## Match the running stock configuration

Read the running device tree before choosing a display profile. The bootloader can replace the image-default panel selector at runtime. An image default alone does not establish the installed panel variant. Preflight checks the live selector, timing cells and all five control GPIO descriptors before staging.

The stock GC9503 profile uses 480×800 pixels, a 25 MHz pixel clock, horizontal total 510 and vertical total 844. Its 39 initialization-table entries produce 487 command/data words, with a 20 ms delay after display-on. The driver uses the stock reset delays and auxiliary PB9 output-low setting.

The batch preserves boot I/O-bias settings for PB, PD and PE, including the bank shared with the PD22 CPU PWM pad. RGB pin selection excludes PD22 and preserves boot drive/pull settings. Backlight and CPU-regulator PWM consumers remain disabled; the existing backlight state is retained during the check.

## Prepare and validate

Add `--peripheral-drivers` to both the [diagnostic userspace and kernel builds](diagnostic-image.md). The kernel option is restricted to the Plus diagnostic profile and includes the existing channel-5-only PWM restriction. Package with the usual `--slot-log --kernel-test` options. Kernel/userspace markers and source hashes must match. Stock-tree references pin every parsed property, node, boot CPU and memory reservation; they omit binary layout and unused buffer bytes. No GPIO, clock, supply or timing property is excluded. Establish a new reference only after independently verifying the original stock kernels, normal boot selection and the hardware profile; do not replace a mismatched hash without that assessment.

Validate the linked pinctrl, PWM, RTC and panel drivers against the selected hardware profile. Check preserved pins, negative paths, command words, timing and GPIO handling. Software validation is separate from electrical, optical and physical-input qualification.

Use the normal [`kernel-test` workflow](../../tools/kernel-test/README.md) for a live trial. Keep the original/default slot intact and retain the [manual recovery fallback](../recovery/kernel-test.md).

## Automated checks and their limits

- **Display:** write and read back a bounded RGB pattern in a qualified 480×800, 32-bit framebuffer, then restore the original pixels. Optical panel output is not established by memory readback.
- **Input:** query Goodix axis capabilities read-only; create a separate virtual device, send three known coordinate pairs through uinput/evdev, verify delivery and destroy it. This does not stimulate the physical touch sensor or run the full touchscreen application.
- **Camera:** query UVC capture devices and attempt one bounded streaming capture, releasing buffers afterward. Save dimensions, byte count and checksum only. Camera images are not stored in logs or issue ZIPs. An absent camera is reported as unenumerated, not as a successful capture.

The helper accepts only the expected framebuffer, uinput, evdev and video character-device numbers. It never opens printer serial ports, changes display modes, grabs physical input devices or starts printer applications.

## Development session with an operator

The optional `--operator-runtime` stage is for a supervised development session. It does not change the normal `kernel-test` defaults or require end users to connect USB or a direct Ethernet cable. Keep the service port in peripheral mode with host VBUS disabled; the existing diagnostic tree guards still apply. The USB link exposes bounded logs and one fixed Wi-Fi input envelope, not a shell, ADB or arbitrary commands.

Prepare the supplicant and its library closure from the pinned official rootfs:

```sh
python3 tools/kernel-test/host/operator-diagnostic.py --rootfs <OFFICIAL_ROOTFS_PAYLOAD> --output work/operator-runtime
```

Pass `--operator-runtime work/operator-runtime` to both the userspace builder and image assembler, together with the peripheral, private wireless and query options. Rebuild the kernel with that userspace. The assembler requires `--kernel-test`, checks the runtime hashes, and rejects an omitted or mismatched bundle. This runtime contains stock executables and libraries; it is a development input, not a redistribution decision or a release payload.

The early checkpoint is saved before optional USB setup. USB setup has a 15-second timeout with a two-second kill allowance, so a blocked setup process cannot hide that checkpoint. This does not guarantee progress through a kernel-level hang.

The session attempts return as soon as its checks finish, with an independent 300-second deadline if they stall. Allow up to 6 minutes 30 seconds from the start for final logging and stock SSH to return before power-cycle recovery. After the read-only wireless inventory finishes, networking and peripheral jobs run concurrently with their own limits. The network job accepts one line on the diagnostic USB serial endpoint within 60 seconds:

```text
K2WIFI1 <SSID_AS_LOWERCASE_HEX> <64_CHARACTER_LOWERCASE_HEX_WPA2_PSK>
```

This is a credential envelope, not a command. Only a 1–32-byte SSID and a derived WPA2 PSK are accepted. No credential belongs in a command line, image, host capture, report or issue ZIP. A development controller must provide it from protected memory over the trusted local USB connection; it is unencrypted on that cable. The receiver disables terminal echo before accepting input, creates a mode-0600 configuration in RAM without overwriting existing files, and never prints the envelope. Stock configuration files and shared storage remain unmounted. WPA3-only, enterprise and open networks are outside this initial helper's scope.

Networking reports association, DHCP, DNS resolution and a bounded request to `http://example.com/` separately. The request sends no printer identity or credentials. It checks HTTP reachability only; a proxy or captive portal can affect the result, and TLS, throughput and long-term stability remain untested. No country override is set. DHCP routes and resolver settings exist only in the initramfs. The helper stops its supplicant, lowers the interface and removes its RAM credential file on exit. Neither side of the PC Ethernet connection is configured by this stage.

The camera job enumerates formats, discrete/ranged sizes and frame intervals with explicit limits and truncation markers. It prefers advertised discrete 1920×1080 MJPEG, then YUYV, and checks what the driver actually negotiates. A bounded run attempts 30 frames, reports frame/error counts and restores the original format after releasing buffers. Only metadata is logged. The underlying interfaces are documented in the [V4L2 format enumeration API](https://docs.kernel.org/userspace-api/media/v4l/vidioc-enum-fmt.html).

The display shows one target at a time: upper left, upper right, center, lower left and lower right. Tap and release each yellow target; its number appears at the top. Each target has a 35-second window. A successful result requires five taps within 35 coordinate units of their targets, with releases between them. Missing devices, coordinate mismatches, event overflow and timeouts cannot become a passing physical-touch result. The original framebuffer contents are restored afterward. An operator must still confirm visible output, orientation and readability.

A manual power cycle remains necessary if automatic return fails. Run the normal report command with `--manual-recovery` afterward; device-check success does not turn a failed automatic return into a passed workflow.

For a smaller static WPA2 runtime and the compiled pre-watchdog shutdown audit, see [lean diagnostic runtime](lean-diagnostic-runtime.md).

## Preserve network settings

Before changing either end of a direct Ethernet connection, back up its network profiles, resolver configuration, addresses, routes and policy rules. Preserve file permissions, ownership and symlink targets. Verify the archive and individual file hashes. Keep credential-bearing recovery backups private and separate from release files, reports and issue ZIPs.

Use temporary addressing for a link test; do not replace existing default routes or edit persistent profiles unnecessarily. Restore through the original network manager and compare the saved state. If internet sharing is introduced later, capture forwarding and firewall state before changing it as well.

USB0 is shared between the development PC device connection and the chamber camera host path. Disconnect the PC cable before restoring host mode. A working ADB device connection does not establish camera availability. After a development session, verify the main camera device mapping, an active `cam_app` capture descriptor and WebRTC response; confirm cloud playback separately. Do not treat the nozzle/secondary camera as evidence that the chamber camera has returned.

The USB-fed Wi-Fi stage occupies USB0 in device mode, so it cannot qualify the chamber camera host path in the same connection arrangement. Its UVC result can refer to the secondary camera. A chamber-camera/network batch needs a separately qualified non-USB way to supply the connection profile; the current USB envelope is not that mechanism. Keep keys out of published images and reports when designing that input path.
