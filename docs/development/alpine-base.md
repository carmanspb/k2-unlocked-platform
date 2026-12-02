# Building the Alpine base filesystem

Use this guide to build the normal ARMv7 base userspace on a Linux development machine.
The result is a rootfs archive and manifest for distribution assembly, not a
ready-to-flash update. The custom K2 kernel is built separately.

The [kernel-test profile](minimal-linux.md) uses restricted Buildroot userspace instead.
Choose that guide when preparing an isolated compatibility test rather than the normal
operating system.

## Prerequisites and build inputs

`platform/rootfs/profiles/system/alpine.lock.json` pins the official minirootfs and the
additional package closure by version, architecture, download URL and SHA-256. The base
archive also pins the packages already installed in the minirootfs. Alpine package
signatures are checked against its bundled signing keys during installation. Keep the
downloaded inputs in a build cache: upstream repositories can remove superseded package
versions. Updating the lock is a deliberate source change, separate from rebuilding an
existing image.

The Linux build host needs Python 3.12+, PRoot, a static `qemu-arm` executable and an
ARM musl cross compiler for the native read-only storage checker. Use host distribution
packages for those tools; they do not enter the image. PRoot requires ptrace permission.
It provides unprivileged filesystem translation, not a security boundary for untrusted
package scripts. Only use reviewed, pinned inputs. QEMU user-mode tests use the host
kernel and do not qualify the K2 kernel.

The [kernel-test build](minimal-linux.md#host-prerequisites-and-userspace-build)
supplies a checksum-pinned Bootlin musl toolchain. Its
`work/rootfs-build/build/host/bin/arm-linux-gcc` can be passed to `--cc`; only the
compiler is shared, not the diagnostic filesystem or startup. Alternatively, provide a
pinned ARM Linux musl toolchain on the host. The manifest records its target, version
and compiler-driver hash.

From the repository root:

```sh
python3 platform/build/build-alpine.py \
  --cache work/alpine-packages --output work/alpine-system \
  --proot /usr/bin/proot --qemu /usr/bin/qemu-arm \
  --cc arm-linux-musleabihf-gcc --fetch
```

Omit `--fetch` for an offline rebuild. Use a new output directory for each build. The
builder executes the ARM package scripts and triggers, verifies the installed package
inventory, configures OpenRC runlevels and exports `artifacts/rootfs.tar` with a
manifest. The export preserves numeric service-account ownership from apk's installed
database and fixes timestamps without importing build-host IDs. Manifests contain no
developer-PC paths. Compare independent builds before claiming reproducibility.

## What the archive contains

The package set includes Dropbear, ifupdown-ng, wpa_supplicant, wireless-regdb,
chrony, CA certificates, Python, timezone data and administration tools with
standard OpenRC services. It includes nginx at `/usr/sbin/nginx` and runtime
libraries for sodium, JPEG and OpenBLAS under `/usr/lib`. Alpine supplies NumPy,
SciPy, typing extensions, Pillow, Tornado, PyYAML and Zeroconf under the system
Python site-packages directory. The export omits compiler headers from those
packages and build files from the virtual environments. Camera snapshots use `/usr/bin/ffmpeg`. Wi-Fi status can use
`/usr/sbin/iwgetid`. The generic runlevels
leave nginx disabled. Distribution assembly supplies the Fluidd and Mainsail
assets, nginx configuration and proxy routes.
See the [Python runtime contract](python-runtime.md) for application ABI checks.
It excludes a distribution kernel, sudo, application stacks and BusyBox's setuid
helper. The custom K2 kernel is built separately.

OpenRC mounts `/run` in RAM. The profile's fstab supplies bounded tmpfs mounts for
`/tmp` and `/var/log`, so temporary files and runtime logs do not survive a reboot or
write continuously to flash. It contains no factory-device mounts.

Root is the only interactive account. Packaged system accounts remain available with
login disabled. Generic images have locked passwords, no SSH host keys and no Wi-Fi
credentials. The OpenRC SSH service refuses startup until persistent authentication and
per-printer host keys have been provisioned. Generic startup enables loopback only;
distribution provisioning supplies physical interface configuration without importing
stock startup scripts.

The [storage contract](../architecture/platform-storage.md) governs persistent state
activation. Rootfs assembly does not implement partition installation, migrations, stock
recovery or automatic persistent-directory selection. Do not boot the standalone archive
as a finished distribution. A complete image needs the qualified runtime/storage
integration and matching custom kernel.

Platform supplies OpenRC service integration. Main K2 Unlocked selects the application
artifacts, configuration and enabled services for full image assembly. Moonraker
service-control integration is tracked in [Moonraker
#2](https://github.com/carmanspb/k2-unlocked-moonraker/issues/2). The distribution owns
updates; Moonraker's update manager is not used for them.

## Checking the result

```sh
python3 -m unittest tests.rootfs.test_alpine -v
```

Also execute representative ARM commands and packaged service checks against the
assembled tree, compare repeat builds, and qualify boot, writable runtime paths,
network configuration, persistent SSH identity and shutdown in a full VM before
hardware trials. Host/unit checks alone do not prove those behaviors.

## Python dependency environments

Build the APK-only system first. Keep the PyPI inputs and separate build APKs
named in `python-inputs.lock.json` and `python-build-apks.lock.json` in local
caches. The wheel builder copies the generic system target into a disposable
tree, verifies the cached sources and installs the compiler there.

```sh
python3 platform/build/build-component-wheels.py \
  --base-target work/alpine-system/target \
  --apk-cache work/python-build-apks --python-cache work/python-inputs \
  --output work/python-build --proot /usr/bin/proot --qemu /usr/bin/qemu-arm
```

Use `--cross-cc` with the pinned ARM musl toolchain to cross-build CFFI and
streaming-form-data on a host with Python 3.14, pip and setuptools 78.1.1.
The other source wheels still build in the disposable Alpine tree.

Pass `--wheelhouse work/python-build/wheels` to `build-alpine.py` with a new
output directory. The builder checks dependency versions and imports in each
target virtual environment before exporting. The manifest records the lock and
wheel hashes. Omitting `--wheelhouse` yields the APK-only build used to bootstrap
the disposable wheel builder. Compare independent wheel builds before reporting
bit-for-bit reproducibility.
