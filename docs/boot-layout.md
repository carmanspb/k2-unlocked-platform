# Stock-address boot layout validation

A boot on QEMU's default load address does not check the candidate's Android-header handoff addresses. `smoke-stock-addresses.py` executes the candidate's actual compressed kernel and built-in userspace at `0x40008000`, preserving the original payload and device-tree allocation sizes. It replaces only the hardware description with QEMU virt devices and supplies the same entry registers through a small trampoline.

## FDT placement

The separate bootloader tree uses `0x42800000`; the kernel entry is `0x40008000` and the boot-image input is `0x43000000`. The FDT must remain outside decompression workspace and coprocessor reservations. Revalidate actual payload sizes after changes to compression, configuration or initramfs.

Preserve the original/default slot and use the qualified one-shot path. Software layout checks do not establish safe hardware cleanup, secure-monitor behavior, reset or recovery. See the [hardware validation scope](kernel-validation.md#stock-address-control-and-no-usb-peripheral-batch).

## Reproduce the check

Supply the QEMU executable and the device-tree compiler from the matching kernel build:

```sh
python3 scripts/smoke-stock-addresses.py \
  --image <PREPARED_DIAGNOSTIC_DIRECTORY> \
  --qemu <QEMU_SYSTEM_ARM> --dtc <BUILT_DTC> \
  --mode svc --output work/stock-address-svc
python3 scripts/smoke-stock-addresses.py \
  --image <PREPARED_DIAGNOSTIC_DIRECTORY> \
  --qemu <QEMU_SYSTEM_ARM> --dtc <BUILT_DTC> \
  --mode hyp --output work/stock-address-hyp
```

A private Unix GDB socket pauses QEMU at the compressed entry and again at the decompressed entry. The check verifies the entry bytes against the Linux Image extracted from the actual zImage. It compares the passed FDT prefix before and after decompression, then checks userspace startup and which tree was selected. Both SVC and HYP entry modes must match their observed CPSR values.

The candidate's DSP and shared-buffer reserved ranges are mirrored in the virtual tree and filled with sentinel data in emulated RAM. The sentinel data must survive decompression. All reads and writes are to emulator memory; the tool does not connect to a printer or change a real partition, register, boot selector or service.

A passing check requires preserved FDT bytes through decompression, correct entry mode and bytes, preserved coprocessor ranges and diagnostic userspace startup. Later reuse of an unreserved passed-tree buffer is reported separately.
