# K2 Unlocked kernel features

K2 Unlocked brings Linux 6.18.66 to K2 Plus and K2 Pro, with hardware support and optimizations for the printer.

## One kernel for K2 Plus and K2 Pro

The kernel automatically selects the hardware configuration for your model. Both printers use the same kernel image while retaining their own display, networking, and restart settings.

## USB accessories and hubs

Support for USB hubs, storage, and serial devices allows accessories such as Cartographer to connect to the printer. Each accessory still needs its matching application configuration.

## Lower CPU load during camera streaming

Fewer camera interrupts mean the CPU spends less time handling repetitive USB notifications, leaving more processing capacity for printing and other services.

This optimization applies to the internal camera controller. External USB devices keep their shorter response interval.

## Hardware H.264 decoding

The Cedrus driver gives compatible camera software access to the printer's video engine. Hardware decoding reduces the CPU work needed to turn compressed H.264 video into frames for snapshots and image processing.

## Hardware RGB conversion and resizing

The G2D driver lets compatible applications convert decoded camera frames to RGB and resize them using dedicated hardware. This offloads work that would otherwise run on the CPU, without requiring a desktop graphics stack.

It supports NV12-to-RGB24 conversion, BT.601 and BT.709 color standards, and both limited and full color ranges. Applications must use this interface to benefit from it.

## Touchscreen and correct colors

Display, backlight, and touch-input support retain the printer's built-in touchscreen. Corrected display routing addresses the intermittent blue tint without changing interface colors or themes.

## Wi-Fi, Ethernet, and IPv6

Board-specific Wi-Fi and Ethernet support connect the printer to your network. IPv6 adds support for modern network addressing, while TCP SYN cookies help protect against connection-flood attacks.

## Printer controller communication

Serial and CAN support provide the communication paths used by printer software to reach the machine's controllers.

## Optional compressed memory

zram support allows part of RAM to hold compressed data when explicitly enabled. This can help with memory pressure from additional workloads. It is available as an optional module; no swap pool is allocated by default.

## Kernel handoffs with kexec

kexec support allows a running K2 Unlocked system to load another kernel into memory and start it without going through the bootloader. This provides a foundation for kernel testing and maintenance tools.

## More useful performance measurements

Interrupt-time accounting separates time spent handling hardware interrupts from other CPU work. This makes it easier to identify bottlenecks and measure whether an optimization actually helps.

## Protected firmware memory

The kernel keeps memory reserved for the printer's firmware and bootloader out of normal allocations. Preserving those regions supports reliable operation and kernel handoffs.
