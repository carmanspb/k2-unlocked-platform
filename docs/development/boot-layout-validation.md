# Testing the boot-image memory layout

This guide checks a packaged kernel at its intended printer load addresses in QEMU. Use
it after changes to compression, initramfs size, device-tree packaging or boot-image
headers. The addresses and reserved regions are described in the [boot-image memory
reference](../architecture/boot-layout.md).

You need the prepared diagnostic image, a full-system ARM QEMU executable and the
device-tree compiler from the matching build. All memory and disk activity in these
checks belongs to the emulator.

## Running both entry-mode checks

Supply the QEMU executable and the device-tree compiler from the matching kernel build:

```sh
python3 compatibility-check/build/smoke-stock-addresses.py \
  --image <PREPARED_DIAGNOSTIC_DIRECTORY> \
  --qemu <QEMU_SYSTEM_ARM> --dtc <BUILT_DTC> \
  --mode svc --output work/stock-address-svc
python3 compatibility-check/build/smoke-stock-addresses.py \
  --image <PREPARED_DIAGNOSTIC_DIRECTORY> \
  --qemu <QEMU_SYSTEM_ARM> --dtc <BUILT_DTC> \
  --mode hyp --output work/stock-address-hyp
```

A private Unix GDB socket pauses QEMU at the compressed entry and again at the
decompressed entry. The check verifies the entry bytes against the Linux Image extracted
from the actual zImage. It compares the passed FDT prefix before and after
decompression, then checks userspace startup and which tree was selected. Both SVC and
HYP entry modes must match their observed CPSR values.

The candidate's DSP and shared-buffer reserved ranges are mirrored in the virtual tree
and filled with sentinel data in emulated RAM. The sentinel data must survive
decompression. All reads and writes are to emulator memory; the tool does not connect to
a printer or change a real partition, register, boot selector or service.

A passing check requires preserved FDT bytes through decompression, correct entry mode
and bytes, preserved coprocessor ranges and diagnostic userspace startup. Later reuse of
an unreserved passed-tree buffer is reported separately.
