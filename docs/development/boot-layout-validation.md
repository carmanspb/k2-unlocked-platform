# Validate the boot-image layout

Use this procedure to verify the image envelope and the compiled board
selector on a Linux host. See the
[boot-image memory layout](../architecture/boot-layout.md) for load addresses.

1. Confirm that the image fits the 16 MiB kernel slot. Use the image and
   compressed ELF produced by the same [kernel build](kernel-build.md).
2. Run the [compiled selector audit](kernel-build.md#verify-the-build).
   Confirm the expected board tree for each modeled input and verify that
   the original boot arguments survive selection.
3. Compare the SHA-256 digest of the boot image with the firmware assembly
   input. Check that its module release matches the module archive.

Record image hashes and host results in the PR or release record. Use
[hardware validation](kernel-validation.md) for printer-side acceptance.

## Base K2 normal-boot identity proof

The stock Base K2 (factory model F021) and K2 Pro share a mainboard and DSI
panel selectors. Stock firmware reports a generic device-tree compatible
value; the panel selector alone does not identify Base K2. The compatibility
trial explicitly passes its verified model in the one-time boot arguments.
Normal stock boot does not pass that trial marker.

The shared Linux image already contains the Base device tree. The ARM
selector recognizes an incoming explicit `creality,k2` compatible value.
To prepare an **offline proof image** with that normal-boot identity:

```sh
python3 platform/diagnostics/prepare-base-normal-boot.py shared.img base-proof.img \
  --expected-sha256 <reviewed-shared-image-sha256> --factory-model F021
```

Use the checksum from the reviewed kernel manifest and an independently
verified factory identity. The tool rejects other factory models, invalid
containers, and mismatched embedded trees. It preserves the entire shared
compressed Linux payload, appended trees, stock load addresses and header
command line; it replaces only the separate bootloader-facing tree and
recomputes the existing Android header digest. It prints both image hashes
and the unchanged payload hash. It does not alter the input file.

Verify the normal handoff using an already built Scribbler ARM emulator:

```sh
python3 platform/diagnostics/verify-base-normal-boot.py \
  /path/to/qemu-system-arm /path/to/scribbler/tools/k2-kernel/entry.S \
  shared.img normal-boot-logs --expected-sha256 <reviewed-shared-image-sha256>
```

The probe models the stock bootloader loading the actual header addresses and
updating the chosen arguments. It verifies Plus and Pro using the unchanged
shared image, and Base using the derived envelope with both DSI panels and
root slots. The guest reaches the normal root wait without a compatibility
marker. This does not run the stock U-Boot binary, boot a production root
filesystem, or prove optical panel operation.

This is a preparation and emulation proof, not an installable release.
Do not write the output to a boot slot. Base K2 installation is still
disabled. The current Plus/Pro image, normal persistent slot selection and
temporary trial route are unchanged. The future Base installation/update
path must select and authenticate this model-specific envelope using the
verified F021 identity, preserve its exact staged hash, and qualify a
physical normal boot before enabling installation. No persistent U-Boot
model setting is required by this approach. Nothing on the Creality side
is modified; only a task-local K2 Unlocked image is created.
