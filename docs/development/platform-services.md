# Platform service control

All absolute paths below are **printer filesystem paths**. Run these commands
as root in a system-profile image:

```sh
k2-service syslog status
k2-service klog restart
k2-service ssh restart
```

Supported operations are `start`, `stop`, `restart` and `status`. Start is
idempotent for the recorded process instance. Status returns `0` for that
instance running and `3` otherwise. A running process is not an application health check.

Each service has its own private command lock with a three-second deadline.
Stop sends TERM, waits up to five seconds, then sends KILL and checks once more.
There is no automatic restart loop. PID records include the process start time,
and control also matches the executable before signalling it. The controller
rejects stale records before signalling. SSH control manages the server
listener; existing child sessions can outlive a listener restart. Distribution
shutdown and state migration must quiesce every consumer separately.

## Logging

Syslog and kernel logging start from normal platform init. Syslog writes to
`/run/log/messages`, with a 128 KiB rotation threshold and two rotated files.
Runtime logs and PID records live in RAM. Failed activation is recorded with a
fixed message; activation-hook output is discarded rather than retaining private
configuration or unbounded output.

## SSH and persistent settings

The distribution can supply `/usr/libexec/k2-platform/storage-activate` in its
assembled image. It must be an immutable root-owned `0755` regular executable.
Platform init gives it ten seconds plus a two-second termination bound. SSH
starts only after successful activation and a valid
[storage handoff](../architecture/platform-storage.md). Generic platform
artifacts exclude the activation hook and remain closed to SSH by default.

SSH preparation rechecks the handoff before consuming settings. The selected
secrets directory supplies `root-password.sha512` and retains
`dropbear_ed25519_host_key`. The pinned Dropbear key tool creates a missing key
without overwriting an existing one. Preparation validates key ownership,
permissions, type and readability. An invalid published key fails preparation;
it is never silently regenerated. Only recognized interrupted Dropbear temporary
files in that private directory are eligible for cleanup.

The root password is loaded into a RAM-backed shadow file, bound read-only over
this OS image's `/etc/shadow`. Other account entries are preserved. Root's home
binds to `root-home` in the selected platform state directory. Updating an image
does not replace those settings or host keys. Restarting SSH reruns preparation
and loads the selected password. The distribution must keep the handoff stable
while services use it; selecting or migrating another state tree is not a
service-restart operation.

Dropbear listens on port 22, accepts root password login and has public-key
login disabled. Keep password files and state seeds outside generic images,
Git and releases. See the [base-system guide](base-system.md) for host-side seed
preparation.

## Host checks

```sh
python3 -m unittest tests.rootfs.test_platform_services -v
K2_TEST_DROPBEARKEY="${HOST_DROPBEARKEY:?}" \
  python3 -m unittest tests.rootfs.test_platform_ssh -v
```

Lifecycle tests use real disposable processes and host BusyBox. Key tests use a
real host `dropbearkey`, synthetic private settings and stubbed mount commands.
Neither suite changes host mounts or account files. Kernel bind-mount behavior,
actual root login and full startup require separate VM checks; host results do
not establish printer compatibility.
