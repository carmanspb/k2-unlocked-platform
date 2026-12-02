# Checking display, touch and camera drivers

Use this guide to prepare a K2 Plus peripheral trial, run its checks and interpret the
results. The supported panel for this batch is the runtime-selected
`gc9503cv_ue_480_800` RGB panel. This is a diagnostic profile, not complete printer
firmware: printer-controller UARTs and applications remain disabled.

Choose the external-root SSH variant for the normal no-USB test workflow. The later
operator-runtime section describes a separate USB-fed development mode; its wiring and
timing are different. Build artifacts are prepared on the host, while
`k2-hardware-check` commands run in the isolated printer trial.

## Match the running stock configuration

Read the running device tree before choosing a display profile. The bootloader can
replace the image-default panel selector at runtime. An image default alone does not
establish the installed panel variant. Preflight checks the live selector, timing cells
and all five control GPIO descriptors before staging.

The stock GC9503 profile uses 480×800 pixels, a 25 MHz pixel clock, horizontal total 510
and vertical total 844. Its 39 initialization-table entries produce 487 command/data
words, with a 20 ms delay after display-on. The driver uses the stock reset delays and
auxiliary PB9 output-low setting.

The batch preserves boot I/O-bias settings for PB, PD and PE, including the bank shared
with the PD22 CPU PWM pad. RGB pin selection excludes PD22 and preserves boot drive/pull
settings. Backlight and CPU-regulator PWM consumers remain disabled; the existing
backlight state is retained during the check.

## Building the matching peripheral profile

For the initramfs diagnostic profile, add `--peripheral-drivers` to both the [diagnostic
userspace and kernel builds](diagnostic-image.md). That variant includes the existing
channel-5-only PWM restriction. Package with the usual `--slot-log --kernel-test`
options. Kernel/userspace markers and source hashes must match. Stock-tree references
pin every parsed property, node, boot CPU and memory reservation; they omit binary
layout and unused buffer bytes. No GPIO, clock, supply or timing property is excluded.
Establish a new reference only after independently verifying the original stock kernels,
normal boot selection and the hardware profile; do not replace a mismatched hash without
that assessment.

Validate the linked pinctrl, PWM, RTC and panel drivers against the selected hardware
profile. Check preserved pins, negative paths, command words, timing and GPIO handling.
Software validation is separate from electrical, optical and physical-input
qualification.

For a matching compiled peripheral candidate, run the RTC image-binding audit and the
linked panel/pinctrl audit using Unicorn and ARM GNU binutils:

```sh
python3 compatibility-check/build/audit-rtc-probe.py --help
python3 compatibility-check/build/audit-peripheral-drivers.py --help
```

The peripheral audit requires `--source` for the patched kernel tree, `--vmlinux`,
`--image` for the paired boot-artifact directory, `--stock-panel-audit` for the
allowlisted panel-command reference, and a fresh `--output`. It pins the Sunxi
source/header layout and checks output-latch shadow behavior in addition to preserved
bias banks and panel transactions. These instruction-level checks model locks,
allocation and peripheral services; they do not qualify physical GPIO levels, panel
output or concurrent hardware.

## External-root SSH variant

The [minimal Linux build](minimal-linux.md) also accepts `--peripheral-drivers` with
`--profile minimal-ssh` on K2 Plus. This is an explicit opt-in; the default minimal
profile still excludes display and capture interfaces. Assemble the matching rootfs and
boot artifacts with the existing minimal assembly tools. The assemblers bind the
peripheral marker, helper sources, kernel and modules. Use the reviewed `kernel-test`
workflow for installation, trial and restoration.

This variant keeps USB host wiring and the independent timed return. CPU frequency
control, all PWM drivers, GPIO/I²C userspace interfaces, printer MCU UARTs, USB serial
drivers and synthetic input injection remain disabled. USB serial probe itself can send
configuration requests; passive enumeration is separate from controller or motor-driver
communication.

After authenticated SSH into the isolated trial, optional checks are:

```sh
k2-hardware-check --local
k2-hardware-check --internet
```

The checks require the peripheral rootfs marker, protected read-only root and
network-ready gates. The local check runs bounded camera and input-info probes. It
preserves the loading artwork and never invokes the helper's legacy input-injection or
operator modes. The explicit screen test performs framebuffer readback and shows the
colour bars. A completion marker means the commands finished, not that the hardware
passed. Inspect the individual results in the private bounded log. Framebuffer readback
does not prove visible output, and touch ranges do not prove touch accuracy. Physical
confirmation remains an operator step.

The local check also records Ethernet controller presence and the current link state
without configuring the interface or contacting another machine. It works with no cable
or peer. No carrier is reported separately from an unavailable carrier reading on an
administratively down interface. A detected link proves neither internet access nor data
transfer; traffic remains untested unless the optional developer peer check is
explicitly selected. Run `k2-hardware-check --ethernet-info` for this read-only
inventory alone.

Camera probing lists advertised formats, sizes and frame intervals. It selects an
advertised 1080p MJPEG or YUYV mode when available, captures a bounded series and saves
its first valid frame under the **printer filesystem path**
`/run/private/camera-video<N>.frame`, mode `0600`. Existing files and symlinks are not
overwritten. Frames stay in RAM and must be retrieved before the timed return if needed;
they are not included in slot logs or issue reports. Keep images private because their
visual content may reveal personal surroundings.

The internet check uses the trial DHCP resolver and a bounded, credential-free HTTP
request to `example.com`. It checks DNS and public HTTP reachability, not TLS. It does
not change persistent networking. Optional text results are included in the bounded
trial snapshot; raw DNS/HTTP output remains private.

### Bundled splash and physical touch check

The peripheral minimal-rootfs assembler includes the still artwork from
`compatibility-check/assets/splash.png`. Host assembly requires Pillow (`python3-pil`); it
converts the image to fixed RGB bytes, so the trial needs no image decoder. Asset and
renderer hashes are checked by boot assembly. The labels use a pre-rendered Noto Sans
subset, with its license included in the rootfs. Regenerate that subset with `python3
compatibility-check/build/screen-font.py`.

After protected storage setup, the boot display job shows the artwork with the label
“Kernel compatibility test”. Missing display hardware is bounded and does not block SSH.
Framebuffer readback alone does not establish that the picture is visible. Before
painting, the helper disables the framebuffer console's cursor blink and checks the
setting. An unavailable cursor control is logged separately; it does not imply a failed
display or touch sensor.

The regular loading screen explains that checks start automatically, then names Wi-Fi,
internet access, camera checks, screen preparation, saving results and returning to the
original firmware. It shows no elapsed clock. Stage updates are paused during colour
bars and touch targets; a draw lock also prevents an already-running update from
painting over that sequence. Messages describe the current operation, not a passing
result.

With the operator at the screen, run over trial SSH:

```sh
k2-hardware-check --screen-test
```

The sequence shows the splash for three seconds, RGB bars for four seconds, then five
yellow targets: upper left, upper right, centre, lower left and lower right. Tap each
target within eight seconds. The helper uses physical Goodix events, with no synthetic
touch injection or camera capture. Only a `physical-touch-targets-passed` result
qualifies all five press/release pairs; command completion alone does not. Confirm
visible output, orientation and readability separately.

The default rotation is clockwise. `--screen-test-ccw` selects the opposite rotation for
an operator check. The check restores the previous image and signals completion on
success, failure or timeout. The return worker notices that signal within one second,
saves bounded final logs, then attempts reboot. The independent 90-second deadline
remains the fallback if the check stalls. Start promptly after SSH becomes available and
retain the normal recovery fallback.

For a batch of separate checks, its coordinator calls `k2-minimal-trial --complete` only
after every check and any RAM evidence retrieval has finished. Individual `--local` and
`--internet` checks do not end a larger batch. The boot splash never signals test
completion.

### Optional cabled Ethernet peer

Ethernet testing is a separate developer check, not a requirement of the regular
end-user workflow. Back up the peer's interface state and scalar network controls first.
On a Linux development PC with Python 3.12+ and iproute2, run the peer tool as root with
an explicitly selected, initially down and unaddressed physical Ethernet interface:

```sh
sudo python3 compatibility-check/build/ethernet-peer.py --interface <WIRED_INTERFACE> --seconds 900
```

The tool temporarily moves only that interface into a dedicated network namespace,
keeping it separate from host DHCP/network management. It serves fixed, non-private
payloads on `192.0.2.2:18080` and restores the interface and network controls when its
bounded lifetime expires or it receives a normal termination signal. It verifies the
original MAC, addresses, administrative state, MTU and host default routes. An
uncatchable kill or host failure can prevent cleanup; retain the backup and check the
restoration result.

In the isolated printer trial, run:

```sh
k2-ethernet-check <STOCK_ETHERNET_MAC>
```

Supply the Ethernet MAC from the same printer's private stock baseline. The check
requires `eth0` to be initially down and unaddressed, rejects conflicting routes,
temporarily uses `192.0.2.1/30`, and verifies fixed 64 KiB transfers in both directions
plus Ethernet RX/TX counters. It restores its original MAC, addressless/down state and
checks that the Wi-Fi default route and RAM resolver did not change. A pass marker is
written only after restoration succeeds. Neither tool changes persistent network
configuration or printer boot settings.

Use the normal [`kernel-test` workflow](../../compatibility-check/README.md) for a live
trial. Keep the original/default slot intact and retain the [manual recovery
fallback](../recovery/kernel-test.md).

## Interpreting individual device checks

- **Display:** write and read back a bounded RGB pattern in a qualified 480×800, 32-bit framebuffer, then restore the original pixels. Optical panel output is not established by memory readback.
- **Input:** query Goodix axis capabilities read-only; create a separate virtual device, send three known coordinate pairs through uinput/evdev, verify delivery and destroy it. This does not stimulate the physical touch sensor or run the full touchscreen application.
- **Camera:** query UVC capture devices and attempt one bounded streaming capture, releasing buffers afterward. Save dimensions, byte count and checksum only. Camera images are not stored in logs or issue ZIPs. An absent camera is reported as unenumerated, not as a successful capture.

The helper accepts only the expected framebuffer, uinput, evdev and video
character-device numbers. It never opens printer serial ports, changes display modes,
grabs physical input devices or starts printer applications.

## Development session with an operator

The optional `--operator-runtime` stage is for a supervised development session. It does
not change the normal `kernel-test` defaults or require end users to connect USB or a
direct Ethernet cable. Keep the service port in peripheral mode with host VBUS disabled;
the existing diagnostic tree guards still apply. The USB link exposes bounded logs and
one fixed Wi-Fi input envelope, not a shell, ADB or arbitrary commands.

Prepare the supplicant and its library closure from the pinned official rootfs:

```sh
python3 compatibility-check/build/operator-diagnostic.py --rootfs <OFFICIAL_ROOTFS_PAYLOAD> --output work/operator-runtime
```

Pass `--operator-runtime work/operator-runtime` to both the userspace builder and image
assembler, together with the peripheral, private wireless and query options. Rebuild the
kernel with that userspace. The assembler requires `--kernel-test`, checks the runtime
hashes, and rejects an omitted or mismatched bundle. This runtime contains stock
executables and libraries; it is a development input, not a redistribution decision or a
release payload.

The early checkpoint is saved before optional USB setup. USB setup has a 15-second
timeout with a two-second kill allowance, so a blocked setup process cannot hide that
checkpoint. This does not guarantee progress through a kernel-level hang.

The session attempts return as soon as its checks finish, with an independent 300-second
deadline if they stall. Allow up to 6 minutes 30 seconds from the start for final
logging and stock SSH to return before power-cycle recovery. After the read-only
wireless inventory finishes, networking and peripheral jobs run concurrently with their
own limits. The network job accepts one line on the diagnostic USB serial endpoint
within 60 seconds:

```text
K2WIFI1 <SSID_AS_LOWERCASE_HEX> <64_CHARACTER_LOWERCASE_HEX_WPA2_PSK>
```

This is a credential envelope, not a command. Only a 1–32-byte SSID and a derived WPA2
PSK are accepted. No credential belongs in a command line, image, host capture, report
or issue ZIP. A development controller must provide it from protected memory over the
trusted local USB connection; it is unencrypted on that cable. The receiver disables
terminal echo before accepting input, creates a mode-0600 configuration in RAM without
overwriting existing files, and never prints the envelope. Stock configuration files and
shared storage remain unmounted. WPA3-only, enterprise and open networks are outside
this initial helper's scope.

Networking reports association, DHCP, DNS resolution and a bounded request to
`http://example.com/` separately. The request sends no printer identity or credentials.
It checks HTTP reachability only; a proxy or captive portal can affect the result, and
TLS, throughput and long-term stability remain untested. No country override is set.
DHCP routes and resolver settings exist only in the initramfs. The helper stops its
supplicant, lowers the interface and removes its RAM credential file on exit. Neither
side of the PC Ethernet connection is configured by this stage.

The camera job enumerates formats, discrete/ranged sizes and frame intervals with
explicit limits and truncation markers. It prefers advertised discrete 1920×1080 MJPEG,
then YUYV, and checks what the driver actually negotiates. A bounded run attempts 30
frames, reports frame/error counts and restores the original format after releasing
buffers. Only metadata is logged. The underlying interfaces are documented in the [V4L2
format enumeration
API](https://docs.kernel.org/userspace-api/media/v4l/vidioc-enum-fmt.html).

The display shows one target at a time: upper left, upper right, center, lower left and
lower right. Tap each yellow target; its number appears at the top. Each target has a
35-second window. A successful result requires five taps within 35 coordinate units of
their targets, with releases between them. Missing devices, coordinate mismatches, event
overflow and timeouts cannot become a passing physical-touch result. The original
framebuffer contents are restored afterward. An operator must still confirm visible
output, orientation and readability.

A manual power cycle remains necessary if automatic return fails. Run the normal report
command with `--manual-recovery` afterward; device-check success does not turn a failed
automatic return into a passed workflow.

For a smaller static WPA2 runtime and the compiled pre-watchdog shutdown audit, see
[lean diagnostic runtime](lean-diagnostic-runtime.md).

## Preserve network settings

Before changing either end of a direct Ethernet connection, back up its network
profiles, resolver configuration, addresses, routes and policy rules. Preserve file
permissions, ownership and symlink targets. Verify the archive and individual file
hashes. Keep credential-bearing recovery backups private and separate from release
files, reports and issue ZIPs.

Use temporary addressing for a link test; do not replace existing default routes or edit
persistent profiles unnecessarily. Restore through the original network manager and
compare the saved state. If internet sharing is introduced later, capture forwarding and
firewall state before changing it as well.

USB0 is shared between the development PC device connection and the chamber camera host
path. Disconnect the PC cable before restoring host mode. A working ADB device
connection does not establish camera availability. After a development session, verify
the main camera device mapping, an active `cam_app` capture descriptor and WebRTC
response; confirm cloud playback separately. Do not treat the nozzle/secondary camera as
evidence that the chamber camera has returned.

The USB-fed Wi-Fi stage occupies USB0 in device mode, so it cannot qualify the chamber
camera host path in the same connection arrangement. Its UVC result can refer to the
secondary camera. A chamber-camera/network batch needs a separately qualified non-USB
way to supply the connection profile; the current USB envelope is not that mechanism.
Keep keys out of published images and reports when designing that input path.
