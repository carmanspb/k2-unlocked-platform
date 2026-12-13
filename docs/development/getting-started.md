# Start developing K2 Unlocked Platform

Start here on a Linux development host. You can run the host tests and
produce Platform artifacts with an ordinary checkout, without access to a
printer or release signing credentials.

Platform is the operating-system layer of K2 Unlocked firmware. It builds
the Linux kernel for K2 Plus and K2 Pro and an Alpine 3.25.0 ARMv7 base
with OpenRC, device support, and the dependencies applications need. The main K2
Unlocked repository combines these artifacts with applications and printer
defaults. The K2 kernel compatibility check is a separate package that
exercises the selected kernel from stock Creality firmware.

## Build from a fresh checkout

Run the commands in these guides from the Platform repository root. Keep
download caches and compile workspaces under `work/`. The kernel guide
explains where the builder publishes the shared artifacts.

On Ubuntu, install the host test dependencies and start with a baseline run.

```sh
sudo apt-get update
sudo apt-get install -y python3 build-essential patch openssl busybox dropbear-bin python3-pil
python3 -m unittest discover -s tests -v
```

Use Python 3.12 or newer. Run the suite in a development environment that
allows loopback TCP sockets and reads from `/proc/cmdline`.

| Order | Task | Expected result |
| --- | --- | --- |
| 1 | Run the [host tests](../../tests/README.md). See [Contributing](../../CONTRIBUTING.md#build-and-validation) for test tool overrides. | Test results for the checkout, including any skipped checks. |
| 2 | [Build and audit the shared kernel](kernel-build.md). | `kernel/artifacts/<kernel-release>/` contains one versioned boot image, `modules.tar`, `kernel.config`, and `manifest.json`. |
| 3 | [Build the Platform archive](alpine-base.md) from locked APK and Python inputs. | `platform/artifacts/<platform-version>/platform/` contains `rootfs.tar` and `manifest.json`. |
| 4 | [Package the K2 kernel compatibility check](compatibility-build.md) when changing the check or preparing its release. | An installer, a ZIP bundle and a checksum. |
| 5 | Follow the [firmware assembly contract](../architecture/firmware-assembly.md) when handing artifacts to the distribution. | Verified inputs for filesystem staging, slot packing, and the shared installer ZIP. |

The shared kernel build is enough to inspect the compiled board selector.
For an installable firmware candidate, coordinate the selected kernel and
root filesystem with the assembler. Signed maintenance updates have
additional initramfs and verification inputs. Use that final kernel's
recorded digest for both firmware assembly and compatibility packaging.

## Find the code you need to change

| Change | Start here | Verify |
| --- | --- | --- |
| Board selection or kernel support | [Kernel source map](kernel-build.md#kernel-source-map) | Rebuild and run the [compiled selector audit](kernel-build.md#verify-the-build). |
| Base packages or Python dependencies | [System profile](../../platform/rootfs/profiles/system/), [Alpine builder](../../platform/build/build-alpine.py) | Rebuild the archive and check its package inventory, native loading, and Python imports. |
| Settings, ownership, or boot order | [Platform services](platform-services.md), [application service integration](application-service-integration.md), [application OpenRC definitions](https://github.com/carmanspb/k2-unlocked-config/tree/main/services/init.d) | Run the [host tests](../../tests/README.md) and inspect the assembled image’s OpenRC dependencies. |
| Manual firmware installation | [A/B installer](../../platform/slot-trial/k2-install.py), [slot packer](../../platform/build/build-slot-rootfs.py) | Exercise both slot directions, write ordering, and the standalone installer help. |
| Boot selection or update behavior | [Boot selection helper](../../platform/update/boot-selection), [update code](../../platform/update/) | Run the host tests and trace the [boot lifecycle](../architecture/boot-lifecycle.md). |
| Compatibility installer, checks, or reporting | [Installer](../../compatibility-check/installer/install.py), [runtime](../../compatibility-check/runtime/) | Run the compatibility tests and verify a locally built bundle. |

A host build or emulator run establishes only the behavior it exercises.
Use [hardware validation](kernel-validation.md) for a separately authorized
printer trial.
