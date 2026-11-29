# Platform host scripts

- `build/`: build the kernel and base userspace from pinned sources.
- `assemble/`: prepare platform images and private provisioning inputs.
- `validate/`: enforce shared platform configuration requirements.

Run commands from the repository root. Diagnostic builders, audits and VM smoke
checks belong to [`tools/kernel-test/host/`](../tools/kernel-test/host/).
Files intended for the printer belong to the rootfs overlay or a tool's runtime
payload, not this directory. See the [repository layout](../docs/architecture/repository-layout.md).
