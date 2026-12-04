# Boot confirmation

Platform verifies the first boot of a staged installation or update before
promoting the firmware slot. See the [Platform Services overview](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/services-overview.md)
for the intended service lineup and startup dependencies.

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
the [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md) for deployed paths.

## Implementation

For images using the legacy updater handoff, read the [OpenRC definitions](../../platform/update/openrc/) for actual
dependencies and the [boot confirmation entry point](../../platform/update/boot-confirm)
for the startup checks. The
[OpenRC tests](../../platform/tests/test_openrc.py) and
[trial confirmation tests](../../platform/tests/test_trial_confirmation.py)
cover those contracts on the host.
