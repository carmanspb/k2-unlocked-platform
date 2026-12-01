# Managing platform services

The normal Alpine system uses OpenRC to start services in dependency order and manage
their processes. This guide explains service commands, startup settings and the checks
needed when composing or testing an image.

Run these commands in an Unlocked system or disposable test VM, not on the Linux
development host:

```sh
rc-status
rc-service k2-ssh status
rc-service k2-ssh restart
rc-service networking restart
rc-service chronyd status
```

OpenRC owns process lifecycle and reports service state. Platform owns the
service definitions. Main K2 Unlocked selects and configures them during
distribution assembly.

## Application accounts and permissions

Root is the system administrator. SSH provides remote access to that account.
Root handles privileged setup, including mounts, device permissions and networking. Keep Alpine's packaged service identities,
including `chrony`, `klogd` and `nginx`. Use nginx's packaged account for its
workers.

The base image provisions these accounts with locked passwords,
`/sbin/nologin`, and a private primary group. The UID and GID match for
each account.

| Account | UID and GID | Service |
| --- | --- | --- |
| `klipper` | 410 | Klipper, including the Cartographer plugin inside Klippy |
| `moonraker` | 411 | Moonraker |
| `touchscreen` | 412 | Touchscreen UI and its local backend |
| `camera` | 413 | Camera |
| `creality-bridge` | 414 | Creality Bridge |

Fluidd and Mainsail are static files served by nginx. Their files and the
Cartographer plugin need no additional accounts.

Use a shared group only for an identified resource and give membership only
to the services that use it. For example, Moonraker needs access to Klipper's
Unix socket, and the relevant services need their assigned access to shared
G-code files. Set permissions on the socket or directory and validate access
under each service identity. Preserve existing Creality ownership and
permissions on shared UDISK data. Give services access only to their own
private state, required devices and selected shared resources.

## Restricted OpenRC actions

Platform will own `/usr/libexec/k2-unlocked/service-control`. The helper must
authenticate the Moonraker service identity and permit only explicitly
approved service and action pairs. Use fixed OpenRC commands and reject
unknown callers, service names, actions and extra arguments. The root-owned
policy and helper must be unwritable by application accounts. Moonraker calls
the helper and translates the result for its API. See
[Moonraker #2](https://github.com/carmanspb/k2-unlocked-moonraker/issues/2).

The generic base supplies both the packaged and application identities.
Application service definitions, shared resource permissions and the restricted
helper remain assembly work. The developer base runs Platform services only.

## How settings reach a service

`k2-storage` runs after local mounts and before networking, SSH and time services.
The distribution supplies `/usr/libexec/k2-unlocked/storage-activate`, an immutable
root-owned `0755` executable. The platform gives it ten seconds plus a two-second
termination bound, then requires the native read-only [storage
checker](../architecture/platform-storage.md) to succeed.

Generic images exclude that hook. Missing or failed activation blocks dependent remote
services. Hook output is discarded so errors cannot expose credentials. The platform
neither discovers stock directories nor initializes backing storage. Settings and their
mounts must remain stable while consumers are active.

Service stop during shutdown does not disable features, migrate data, erase settings or
regenerate keys. The distribution must stop all consumers before changing the selected
persistent state.

## Configuring and checking SSH

`k2-ssh` uses packaged Dropbear with OpenRC's standard process management. Its
startup preparation loads root's password into a RAM-backed shadow file, bound
read-only over `/etc/shadow`, while preserving locked non-login service accounts.
Root's home binds to the selected `system/root-home` directory.
Preparation uses `findmnt` to identify file bind mounts and verifies their backing
inode before unmounting them. Directory-only mount-point checks are insufficient
when replacing the RAM shadow file during a restart.

The selected secrets directory retains `dropbear_ed25519_host_key`. A missing key is
generated locally; a published key with invalid ownership, permissions or format causes
failure rather than silent regeneration. The helper recognizes only Dropbear's specific
interrupted-write temporary names for cleanup.

Dropbear restricts login to the root group and looks for authorized keys in a separate
empty image directory rather than the persistent root home. Provision password login
only; do not populate that key directory. Forwarding is disabled. Startup preparation
has a twenty-second bound plus two seconds for termination; OpenRC stop uses TERM for
five seconds, then KILL for two. Existing child SSH sessions can outlive listener
shutdown and need separate quiescence during state migration.

## Logs and verification

Packaged syslog and kernel logging use the platform's runtime filesystem. Syslog rotates
at 128 KiB with two retained files. The distribution must supply writable runtime paths
without binding stock state into the system. Logs must not contain passwords, wireless
configuration or Creality account material.

```sh
python3 -m unittest tests.rootfs.test_alpine tests.rootfs.test_system_storage -v
K2_TEST_DROPBEARKEY="${HOST_DROPBEARKEY:?}" \
  python3 -m unittest tests.rootfs.test_platform_ssh -v
```

Host SSH tests use synthetic secrets, a real key tool and stubbed mount commands. Full
VM checks must verify actual bind mounts, authentication, host-key persistence, OpenRC
service actions and failure gating before printer qualification.
