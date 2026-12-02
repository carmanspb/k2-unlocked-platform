# Service startup and boot confirmation

Use this reference to decide which OpenRC dependency an application needs
and what happens when the first boot of a firmware installation fails.

| Service | Startup relationship |
| --- | --- |
| `k2-storage` | Requires local mounts and prepares persistent and runtime storage. |
| `k2-startup-checker` | Requires `k2-storage` and provisions application configuration. It provides the `k2-provision` dependency. |
| `k2-ssh` | Requires storage and networking. SSH can be available while application provisioning fails. |
| Application services | Firmware assembly selects these services. Services that read provisioned settings need the provisioning dependency so OpenRC waits for it. |
| `k2-boot-confirm` | Requires storage and runs after provisioning, SSH, and the listed application jobs when they are scheduled. An OpenRC `after` relationship orders jobs without starting them. |

Root administers the system. The base supplies separate non-login accounts
for Klipper, Moonraker, the touchscreen, camera, and Creality Bridge. nginx
uses its packaged account. Shared configuration and device access rely on
the applicable groups and ownership. See
[Platform services](../development/platform-services.md#application-accounts-and-permissions)
for account details.

## One-time confirmation

Confirmation uses the private installation or update handoff and checks the
running slot, firmware version, kernel release, and one-time boot marker.
It requires successful provisioning and successful OpenRC starts for SSH
and the services declared as required by the firmware assembly. These
checks establish startup results. They do not test heater or motion
functions, application APIs, or continued service health after startup.

The touchscreen can read `/run/k2-unlocked/installation.json` for the
sanitized confirmation state and reason. On failure the service leaves the
session available for inspection if the system can support it. A persistent
receipt records the result. After successful promotion and readback,
confirmation removes the completed handoff and retires its OpenRC runlevel
entry. Without a handoff, the confirmation service has no installation to
process.

See [boot lifecycle](boot-lifecycle.md) for fallback and
[storage and startup provisioning](platform-storage.md) for deployed paths.

## Implementation

Read the [OpenRC definitions](../../platform/services/openrc/) for actual
dependencies and the [boot confirmation entry point](../../platform/services/platform/boot-confirm)
for the startup checks. The
[OpenRC tests](../../platform/tests/test_openrc.py) and
[trial confirmation tests](../../platform/tests/test_trial_confirmation.py)
cover those contracts on the host.
