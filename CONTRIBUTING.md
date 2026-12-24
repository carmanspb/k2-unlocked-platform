# Contributing

This repository owns the kernel, device trees, root filesystem, OS build and base service/boot integration. Follow the [shared contribution policy](https://github.com/carmanspb/k2-unlocked/blob/main/CONTRIBUTING.md) and use the [repository ownership map](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-layout.md) to find where a change belongs.

## Bugs, improvements, and discussions

Use the main [K2 Unlocked tracker](https://github.com/carmanspb/k2-unlocked/issues/new/choose) for bug reports and feature or improvement requests, including platform defects. Use [K2 Unlocked Discussions](https://github.com/carmanspb/k2-unlocked/discussions) for setup questions and ideas. Search existing reports before posting and follow the [shared reporting guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md).

Issues are tracked centrally; implementation changes belong in the component that owns the behavior.

## Changes and pull requests

- Read the relevant build and validation guides before editing. Preserve upstream licenses, copyright notices and acknowledgments.
- Work on a task branch in the owning repository. Reference the central issue in each component PR; link a distribution PR when pins, packaging or integration also change.
- Follow the [shared PR format and review loop](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/pull-requests.md), including past-tense titles, applicable verification and replies to individual review findings. Only the human owner merges.
- Keep writing concise and specific. Follow the [privacy policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md) for code examples, reports and artifacts.

## Build and validation

Start with the [kernel build guide](docs/development/kernel-build.md) and [hardware validation procedure](docs/development/kernel-validation.md). Run the host suite from the repository root:

```sh
python3 -m unittest discover -s tests -v
```

Host checks require Python 3.12+, a native C compiler, GNU patch, OpenSSL,
BusyBox and Pillow (`python3-pil`). SSH readiness checks open disposable
loopback TCP sockets.
Key-preparation checks use host `dropbearkey` or the executable named by
`K2_TEST_DROPBEARKEY`. They report a skip when that tool is unavailable. CI
installs `dropbear-bin` so they run there. A wrapper around the Alpine ARM key
tool and qemu-arm can also exercise the packaged implementation. These are test
dependencies, not additional firmware inputs. For the normal userspace build,
read the [Alpine base guide](docs/development/alpine-base.md).
Ethernet protocol checks use host BusyBox or the executable named by
`K2_TEST_BUSYBOX`, which can wrap the diagnostic ARM BusyBox under qemu-arm.
Kernel builds also require the documented ARM toolchain. Plan live printer
validation separately and preserve the original boot path, identity,
calibration and user data. Host or simulator success does not qualify hardware.

## Documentation

Use `docs/architecture/` for system contracts and design and `docs/development/` for contributor procedures. Owner-facing guides live in the [K2 Unlocked website source](https://github.com/carmanspb/k2-unlocked/tree/main/site/content). Keep commands, prerequisites, safeguards and acceptance criteria in these guides. Put completed test results, progress and rollout status in the relevant PR or release record. Keep raw evidence and recovery backups private and outside Git.
