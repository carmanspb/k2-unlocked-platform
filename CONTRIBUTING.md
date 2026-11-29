# Contributing

This repository owns kernel, device-tree, OS foundation and boot integration. Use the [shared contribution policy](https://github.com/carmanspb/k2-unlocked/blob/main/CONTRIBUTING.md), [repository ownership map](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-layout.md) and [PR policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/pull-requests.md).

## Build and validation

Start with the [kernel build guide](docs/kernel-build.md) and [hardware validation scope](docs/kernel-validation.md). Run:

```sh
python3 -m unittest discover -s tests -v
```

Host checks require Python 3.12+, a native C compiler and GNU patch. Kernel builds also require the documented ARM toolchain. Emulation and hardware validation are separate checks; passing host tests does not qualify a printer.

## Bugs and changes

Report platform bugs here with the affected version, non-unique model/board, reproduction steps, expected behavior and sanitized evidence. Use the owning K2 Unlocked component for interface, camera or printer-control defects; do not file automatically against unrelated upstream projects. Follow the [shared bug-reporting guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md).

Work on a task branch and open a concise PR with a past-tense title, problem/solution summary, key changes and applicable verification. Reply to specific review findings. Only the human owner merges. Retain upstream licenses and acknowledgments; keep private device/account information, credentials, PC paths, raw logs and recovery backups out of Git and release payloads.
