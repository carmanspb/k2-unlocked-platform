# Package the K2 kernel compatibility check

Use this guide to verify packaging locally or prepare the compatibility
assets for a release. The [compatibility reference](../compatibility-check/README.md)
explains the check and its recovery boundaries.

## Build a local bundle

Build the [shared kernel](kernel-build.md) first. From the repository root,
pass its artifact directory to the bundle builder.

```sh
python3 compatibility-check/build/release-package.py \
  --release local-dev \
  --kernel work/kernel/artifacts/shared \
  --output work/kernel-check
```

Use a fresh output directory. Expect `kernel-test-install.py`,
`kernel-test.zip`, and `kernel-test.zip.sha256`. Verify the archive with
`(cd work/kernel-check && sha256sum -c kernel-test.zip.sha256)`. Inspect
the ZIP manifest and compare its kernel release and digest with the
kernel build manifest. This local bundle supports inspection only.

## Prepare release assets

Use the exact versioned shared boot image selected for firmware assembly.
Provide the matching check filesystem with `--trial-rootfs`. The
[bundle builder](../../compatibility-check/build/release-package.py)
checks its recorded kernel release and SHA-256. Use the planned release
tag in place of `local-dev`.

A bundle eligible to start a physical check also requires the reviewed
hardware and recovery qualification passed with `--qualification` and
the recovery guide passed with `--recovery-url`. The builder validates
those inputs before marking the workflow qualified. See the
[hardware validation guide](kernel-validation.md#model-specific-qualification)
for scope and [bundle setup tests](../../compatibility-check/tests/test_kernel_test_setup.py)
for the host-side checks.

For a release, attach the installer, ZIP, and checksum together. The
[printer owner's guide](../user-guide/kernel-compatibility.md) covers
running the published check.
