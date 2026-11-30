# Platform service control

Normal system services use Alpine OpenRC. The commands below are target-system
commands; they must not be run against the development host:

```sh
rc-status
rc-service k2-ssh status
rc-service k2-ssh restart
rc-service networking restart
rc-service chronyd status
```

OpenRC owns process lifecycle, dependencies and service state. Process state is
not a network or application health check. Platform owns OpenRC service definitions and their restricted control interface.
Main K2 Unlocked selects and configures the services during assembly. The
Moonraker adapter for exposing approved service actions is tracked in
[Moonraker #2](https://github.com/carmanspb/k2-unlocked-moonraker/issues/2).

Device setup, mounts, interface configuration and the SSH login service require
privileged operations and use the packaged root service paths. Chrony drops to
its `chrony` account; klogd uses its service account with the logging capability.
Those exceptions do not justify running web, camera or cloud applications as
root. Their integration must define non-login accounts, device/data permissions
and narrowly scoped privileged helpers where needed.

## Settings activation

`k2-storage` runs after local mounts and before networking, SSH and time services.
The distribution supplies `/usr/libexec/k2-unlocked/storage-activate`, an immutable
root-owned `0755` executable. The platform gives it ten seconds plus a two-second
termination bound, then requires the native read-only
[storage checker](../architecture/platform-storage.md) to succeed.

Generic images exclude that hook. Missing or failed activation blocks dependent
remote services. Hook output is discarded so errors cannot expose credentials.
The platform neither discovers stock directories nor initializes backing storage.
Settings and their mounts must remain stable while consumers are active.

Service stop during shutdown does not disable features, migrate data, erase
settings or regenerate keys. The distribution must stop all consumers before
changing the selected persistent state.

## SSH

`k2-ssh` uses packaged Dropbear with OpenRC's standard process management. Its
startup preparation loads root's password into a RAM-backed shadow file, bound
read-only over `/etc/shadow`, while preserving locked non-login service accounts.
Root's home binds to the selected `system/root-home` directory.
Preparation uses `findmnt` to identify file bind mounts and verifies their backing
inode before unmounting them. Directory-only mount-point checks are insufficient
when replacing the RAM shadow file during a restart.

The selected secrets directory retains `dropbear_ed25519_host_key`. A missing key
is generated locally; a published key with invalid ownership, permissions or
format causes failure rather than silent regeneration. The helper recognizes
only Dropbear's specific interrupted-write temporary names for cleanup.

Dropbear restricts login to the root group and looks for authorized keys in a
separate empty image directory rather than the persistent root home. Provision
password login only; do not populate that key directory. Forwarding is disabled.
Startup preparation has a twenty-second bound plus two seconds for termination;
OpenRC stop uses TERM for five seconds, then KILL for two. Existing child SSH
sessions can outlive listener shutdown and need separate quiescence during state
migration.

## Logging and checks

Packaged syslog and kernel logging use the platform's runtime filesystem. Syslog
rotates at 128 KiB with two retained files. The distribution must supply writable
runtime paths without binding stock state into the system. Logs must not contain
passwords, wireless configuration or Creality account material.

```sh
python3 -m unittest tests.rootfs.test_alpine tests.rootfs.test_system_storage -v
K2_TEST_DROPBEARKEY="${HOST_DROPBEARKEY:?}" \
  python3 -m unittest tests.rootfs.test_platform_ssh -v
```

Host SSH tests use synthetic secrets, a real key tool and stubbed mount commands.
Full VM checks must verify actual bind mounts, authentication, host-key persistence,
OpenRC service actions and failure gating before printer qualification.
