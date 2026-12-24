<p align="center">
  <img src="https://raw.githubusercontent.com/carmanspb/k2-unlocked/main/assets/banner.png" alt="K2 Unlocked" width="830">
</p>

<p align="center">
  <a href="https://github.com/carmanspb/k2-unlocked-platform/releases/latest"><img alt="Platform stable release" src="https://img.shields.io/github/v/release/carmanspb/k2-unlocked-platform?filter=%21%2A-%2A&amp;label=Stable&amp;color=238636"></a>
  &ensp;
  <a href="LICENSE"><img alt="License GPL-3.0" src="https://img.shields.io/badge/License-GPL--3.0-0969DA?style=flat"></a>
  &ensp;
  <a href="https://github.com/sponsors/carmanspb"><img alt="Sponsor on GitHub" src="https://img.shields.io/badge/Sponsor%20Me!-white?style=social&amp;logo=github"></a>
  &ensp;
  <a href="https://ko-fi.com/k2unlocked"><img alt="Support K2 Unlocked on Ko-fi" src="https://img.shields.io/badge/Ko--fi-white?logo=kofi&amp;logoColor=F16061&amp;style=social"></a>
</p>

<h4 align="center">
  <a href="https://k2unlocked.org/install.html"><strong>Get K2 Unlocked</strong></a> &middot;
  <a href="https://k2unlocked.org/features/platform/index.html">Platform features</a> &middot;
  <a href="https://k2unlocked.org/features/performance-comparisons/index.html">Performance</a> &middot;
  <a href="https://k2unlocked.org/want-to-help.html">Contributing</a>
</h4>

### K2 Unlocked Platform

K2 Unlocked Platform provides the Linux system and build tools for
[K2 Unlocked firmware](https://github.com/carmanspb/k2-unlocked). It includes
the kernel, matching modules, base filesystem, and kernel compatibility check
for the Creality K2 Plus and K2 Pro.

The current Platform uses a [customized Linux 6.18.66 kernel](docs/features/kernel-features.md)
and an [Alpine Linux 3.25.1 ARMv7 base](docs/features/alpine-platform-features.md)
with boot tools, system services, native libraries, and prebuilt Python
environments for Klipper and Moonraker. The firmware assembly adds the printer
apps, web interfaces, application services, and printer configuration defaults.

If you own a K2 printer, start with the
[compatibility check](https://k2unlocked.org/kernel-compatibility.html).
For website edits, see the
[compatibility guide’s Markdown source](https://github.com/carmanspb/k2-unlocked/blob/main/site/content/get-k2-unlocked/01-kernel-compatibility.md).

If you build or maintain Platform, see
[what the base filesystem includes](docs/platform/README.md#what-platform-adds-on-top-of-the-kernel),
the [developer quickstart](docs/development/getting-started.md), or the
[documentation index](docs/README.md).

## Acknowledgments

Thanks to [Jacob10383](https://github.com/Jacob10383/k2-plus-custom-firmware)
for filling up some gaps in my own Creality K2 Plus kernel and linux research and inspiring me to finally do full cycle kernel and distributive work to make what was used only by me available to the community.

## Licenses and third-party notices

The repository includes the [GNU General Public License, version 3](LICENSE).
Where a source file carries an SPDX identifier or a license notice, follow
the terms identified in that file. Third-party components keep their own
licenses and copyright notices.

| Component | License and provenance |
| --- | --- |
| Linux kernel and matching modules | The kernel is licensed under GPL-2.0-only. The Linux syscall exception applies where identified in the source. See the [Linux kernel licensing rules](https://docs.kernel.org/process/license-rules.html) and the [Platform kernel sources and build inputs](kernel/). |
| Alpine Linux userspace | Packages keep their individual licenses. The [Alpine APK lock](platform/rootfs/profiles/system/alpine.lock.json) records the version, source URL, checksum, and declared license for each locked package. Examples include musl (MIT), BusyBox and apk-tools (GPL-2.0-only), OpenRC and nginx (BSD-2-Clause), and Dropbear (MIT). See the [Alpine package index](https://pkgs.alpinelinux.org/packages). |
| Python and prebuilt environments | CPython uses the Python Software Foundation License Version 2 and includes other notices listed in its [license documentation](https://docs.python.org/3.14/license.html). Python dependencies retain their own licenses. The [Python input lock](platform/rootfs/profiles/system/python-inputs.lock.json) identifies the exact source archives and wheels. |
| FFmpeg | The Alpine lock lists both GPL-2.0-or-later and LGPL-2.1-or-later. The applicable terms depend on the build configuration. See [FFmpeg's licensing notes](https://ffmpeg.org/legal.html). |
| Noto Sans | The compatibility check packages Noto Sans under the SIL Open Font License 1.1. See the included [copyright and license notice](compatibility-check/assets/Noto-LICENSE). |
| Buildroot | Used for diagnostic builds. Buildroot itself is GPL-2.0-or-later, and the packages it builds retain their own licenses. See the [Buildroot manual's licensing section](https://buildroot.buildroot.org/downloads/manual/manual.html). |

## Affiliation, risk, and warranty

K2 Unlocked Platform is part of K2 Unlocked, an independent open-source
project for Creality K2 printers. Creality has no affiliation with
K2 Unlocked and does not endorse it. K2 Unlocked does not bundle
proprietary Creality code, scripts, or binaries. The printer's controllers
and MCUs continue to run the Creality firmware already installed on them.

Installing or running K2 Unlocked software or the kernel compatibility
check can damage the printer, cause data loss, or incur recovery costs.
The compatibility check presents these risks and asks you to acknowledge
them before staging the test.

To the extent permitted by applicable law, K2 Unlocked provides all
source code, binaries, images, tools, documentation, and other materials
from its repositories “as is” without warranty. To the same extent, the
project's authors, contributors, and distributors are not liable for loss
or damage arising from use of those materials and have no obligation to
provide support, recovery, repairs, replacement hardware, or compensation,
unless they separately agree in writing or applicable law requires it.
Reporting a problem does not create such an obligation.
