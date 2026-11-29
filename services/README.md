# Service ownership

Keep platform-owned service definitions here when introducing the production
service manager integration. Platform services cover OS facilities such as
storage and networking. Application components supply their own service
definitions and lifecycle requirements with their release artifacts.

Maintain one authoritative definition for each service. Assembly installs the
definitions into the rootfs; do not maintain a second editable copy in
`rootfs/overlay/`. Keep integration with component services separate from the
platform services themselves.

The restricted minimal image uses BusyBox init files in the rootfs overlay.
Verification-only startup, logging and return workers belong to
[`tools/kernel-test/runtime/`](../tools/kernel-test/runtime/); they are not the
production service lifecycle.
