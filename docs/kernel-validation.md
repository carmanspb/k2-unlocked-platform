# Kernel hardware validation

Hardware results cover the **K2 Plus F008** running stock firmware **1.1.8.0** as its original firmware, with the restricted Linux **6.18.37** diagnostic profile. K2 Pro has build coverage only; base K2 is outside this integration. These results do not establish standard-profile or full printer support.

## Observed results

| Component | Evidence | Limits |
| --- | --- | --- |
| Boot and userspace | Appended-tree kernel reached diagnostic userspace; both CRC-checked checkpoints were recovered without USB | Restricted profile only |
| CPU/SMP and timer | Two CPUs activated in SVC mode; architectural timer registered | No stress, frequency/voltage, accuracy or suspend qualification |
| Internal MMC | DDR MMC enumerated; marked inactive-slot log window was written and recovered | Shared ext4 journal recovery blocks filesystem logging; no repair attempted |
| USB | Service-port gadget and USB1 external-hub enumeration observed | USB0 host operation and chamber-camera capture unqualified in the diagnostic profile |
| Ethernet | D1 MAC and RTL8201F PHY initialized with the optional reference clock | Link and packet transfer unqualified |
| Broadcom Wi-Fi | BCM4345 revision 9 SDIO binding, same-printer firmware initialization and read-only capability queries passed; interface stayed down | Candidate reported 43 channel entries versus stock's 26; runtime regulatory profiles differed. Association, RF behavior and traffic unqualified |
| Platform providers | Clock, pinctrl, power-domain, SRAM and read-only SID provider binding observed | Clock rates, power transitions and pin ownership need board-specific qualification; raw fuse values were not collected |
| SoC temperature | Idle readings available without warning splats | Accuracy, load behavior, cooling and thermal trips unqualified |
| RTC | Stock-compatible 2020 epoch and short counter progression passed | Absolute accuracy, retention, alarms and setters unqualified; RTC NVMEM and automatic synchronization disabled |
| Goodix touch | GT911 initialization, input capabilities and three virtual touch deliveries passed | Physical touch coordinates, orientation and gestures unqualified |
| Display | Framebuffer pattern write/readback passed | Optical output unqualified |
| Secondary camera | UVC advertised MJPEG modes through 1600×1200; one frame returned with one capture error | Not a clean capture pass or evidence of 1080p chamber-camera support |
| Restricted PWM | Channel-5-only provider registered with consumers disabled | No waveform, backlight or CPU regulator output qualification |
| Motion, heaters and MCU links | No actuator commands or printer application ran | Controller communication, motion, heaters, probes and printing unqualified |

No panic, oops or kernel `WARNING:` splat appeared in the captured windows. Short diagnostic runs do not establish long-term stability.

## Stock-address control and no-USB peripheral batch

The separate-tree address `0x42800000` passed a stock-kernel control using the unchanged 5.4.61 payload and a read-only stock-root handoff into RAM. Stock SSH returned automatically; original kernel hashes and the complete logical boot environment were restored.

The 6.18.37 peripheral batch at the same address reached userspace and saved both checkpoints. Same-size SVC/HYP emulation preserved the passed device tree and coprocessor reservations before the hardware trial. This qualifies the tested payload layout, not every future image; rerun the [boot-layout checks](boot-layout.md) when payloads change.

## Watchdog-first normal restart

The tested Plus peripheral profile returned through normal reboot when the Sunxi watchdog restart priority was raised from 128 to 255, ahead of PSCI's 129. Expiry, emergency and stock-wait modes were off. Normal device shutdown, CPU stopping and the upstream watchdog reset sequence remained unchanged.

Stock SSH returned within the three-minute window without external power control. Both checkpoints were recovered. The report verified the original A/B kernel hashes, unchanged bytes outside the reserved log window and complete logical boot environment. Independent checks confirmed the original default slot, clear one-shot state, stock ready/idle state, zero heater targets, camera capture and WebRTC processes. Cloud playback was not tested.

The compiled probe and priority setter confirmed the 255-versus-129 ordering. The unchanged reset callback passed 30 synthetic register-state cases; both stock-address ARM entry modes passed. The result qualifies only this board/profile and does not establish support for all models, loaded operation or power-off.

The fix remains the explicit Plus diagnostic option `--watchdog-first-restart-probe`. Standard builds retain their existing defaults. See [restart controls and audits](watchdog-restart.md).

## Recovery and evidence boundaries

Trials retained the original normal slot selection and used a backed-up inactive slot with a reserved, marked log window. Reports verified restoration of both original kernel hashes and the complete logical boot environment. Power-cycle recovery was exercised for failed automatic returns. This is not a bare-metal recovery guarantee or permission to overwrite identity, calibration, user storage or bootloader areas.

The [kernel-test workflow](../kernel-test/README.md) reports device checks separately from automatic return and restoration. Manual recovery makes the overall workflow fail even if device checks completed. Missing or truncated evidence is inconclusive.

Raw logs, device-specific firmware inputs, recovery backups and identity-bearing images remain outside Git and release payloads. Published evidence records only model/firmware scope, bounded results and reproducible software checks.
