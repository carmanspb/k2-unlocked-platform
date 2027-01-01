#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stage the reviewed K2 drivers in a Linux 6.18.66 source tree."""
from pathlib import Path
import argparse
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
LINUX_VERSION = "6.18.66"
PATCH_DIRECTORY = ROOT / "kernel/patches" / LINUX_VERSION
MARKER = "K2 Unlocked board support"


def apply_emac_clock_patch(source):
    patches = [PATCH_DIRECTORY / name for name in (
        "0001-net-d1-external-phy-clock.patch", "0002-dt-d1-external-phy-clock.patch")]
    commands = [["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source),
                 "-i", str(patch)] for patch in patches]
    # Validate every file before writing; refuse a partially applied series.
    reverse = [subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True)
               for command in commands]
    if all(result.returncode == 0 for result in reverse):
        return
    forward = [subprocess.run(command + ["--dry-run"], capture_output=True)
               for command in commands]
    if any(result.returncode for result in forward):
        raise ValueError("Unexpected D1 EMAC driver/binding source; patch not applied")
    for command in commands:
        subprocess.run(command, check=True, capture_output=True)


def apply_rtc_epoch_patch(source):
    patch = PATCH_DIRECTORY / "0003-rtc-k2-plus-stock-day-counter.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source),
               "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"],
                      capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ["--dry-run"], capture_output=True).returncode:
        raise ValueError("Unexpected RTC source; epoch patch not applied")
    subprocess.run(command, check=True, capture_output=True)


def apply_peripheral_bias_patch(source):
    patch = PATCH_DIRECTORY / "0004-pinctrl-k2-peripheral-preserve-boot-bias.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ["--dry-run"], capture_output=True).returncode:
        raise ValueError("Unexpected pinctrl source; boot-bias preservation patch not applied")
    subprocess.run(command, check=True, capture_output=True)


def apply_minimal_root_patch(source):
    patch = PATCH_DIRECTORY / "0007-init-k2-minimal-root-isolation.patch"
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected init/root-mount source; minimal root patch not applied')
    subprocess.run(command, check=True, capture_output=True)


def apply_wifi_country_hint_patch(source):
    patch = PATCH_DIRECTORY / "0008-brcmfmac-opt-in-country-hint-isolation.patch"
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected brcmfmac source; country-hint isolation patch not applied')
    subprocess.run(command, check=True, capture_output=True)


def apply_ehci_threshold_patch(source):
    patch = PATCH_DIRECTORY / "0014-usb-ehci-default-one-ms-interrupt-threshold.patch"
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected EHCI source; interrupt threshold patch not applied')
    subprocess.run(command, check=True, capture_output=True)


def apply_ehci_controller_threshold_patch(source):
    patch = PATCH_DIRECTORY / "0016-usb-ehci-controller-interrupt-threshold.patch"
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected EHCI source; controller threshold patch not applied')
    subprocess.run(command, check=True, capture_output=True)


def apply_driver_patch(source, name):
    patch = PATCH_DIRECTORY / name
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected driver source for ' + name)
    subprocess.run(command, check=True, capture_output=True)


def apply_cedrus_sram_patch(source):
    patch = PATCH_DIRECTORY / '0015-media-cedrus-allow-fixed-sram.patch'
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected Cedrus source; fixed SRAM support not applied')
    subprocess.run(command, check=True, capture_output=True)


def stage_boot_device_tree_selection(source):
    patch = PATCH_DIRECTORY / "0010-arm-select-embedded-k2-device-tree.patch"
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode:
        if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
            raise ValueError('Unexpected ARM decompressor source; device-tree selector not applied')
        subprocess.run(command, check=True, capture_output=True)
    compressed = source / 'arch/arm/boot/compressed'
    shutil.copyfile(ROOT / 'kernel/boot/k2-device-tree.h', compressed / 'k2-device-tree.h')


def apply_tcon_route_patch(source):
    patch = PATCH_DIRECTORY / '0015-drm-d1-separate-initial-mixer-routes.patch'
    command = ['patch', '--batch', '--force', '--fuzz=0', '-p1', '-d', str(source), '-i', str(patch)]
    if subprocess.run(command + ['--dry-run', '--reverse'], capture_output=True).returncode == 0:
        return
    if subprocess.run(command + ['--dry-run'], capture_output=True).returncode:
        raise ValueError('Unexpected TCON TOP source; routing correction not applied')
    subprocess.run(command, check=True, capture_output=True)


def apply_board_patches(source):
    apply_emac_clock_patch(source)
    apply_driver_patch(source, '0023-net-sun8i-stable-ethernet-mac.patch')
    apply_tcon_route_patch(source)
    apply_driver_patch(source, '0020-drm-d1-dsi-clock-at-bind.patch')
    apply_driver_patch(source, '0021-drm-sun4i-k2-spi-open-flow.patch')
    apply_driver_patch(source, '0022-serial-8250-dw-allwinner-d1-uart.patch')
    apply_ehci_threshold_patch(source)
    apply_ehci_controller_threshold_patch(source)
    apply_driver_patch(source, '0017-uvc-chamber-packet-batching.patch')
    apply_driver_patch(source, '0018-uvc-chamber-bulk-irq.patch')
    apply_driver_patch(source, '0019-uvc-camera-modes.patch')
    apply_cedrus_sram_patch(source)
    stage_boot_device_tree_selection(source)
    apply_rtc_epoch_patch(source)
    apply_peripheral_bias_patch(source)
    apply_minimal_root_patch(source)
    apply_wifi_country_hint_patch(source)
    patch = PATCH_DIRECTORY / "0011-clk-k2-ignore-stock-clock-override.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        subprocess.run(command, check=True, capture_output=True)
    patch = PATCH_DIRECTORY / "0012-pinctrl-sunxi-serialize-bank-regulators.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        subprocess.run(command, check=True, capture_output=True)
    patch = PATCH_DIRECTORY / "0013-vt-hide-console-cursor-by-default.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        subprocess.run(command, check=True, capture_output=True)
    patch = PATCH_DIRECTORY / "0005-watchdog-k2-stock-wait-probe.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        if subprocess.run(command + ["--dry-run"], capture_output=True).returncode:
            raise ValueError("Unexpected watchdog source; diagnostic wait patch not applied")
        subprocess.run(command, check=True, capture_output=True)
    patch = PATCH_DIRECTORY / "0006-watchdog-k2-first-restart-probe.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source), "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        if subprocess.run(command + ["--dry-run"], capture_output=True).returncode:
            raise ValueError("Unexpected watchdog source; restart-priority patch not applied")
        subprocess.run(command, check=True, capture_output=True)
    patch = PATCH_DIRECTORY / "0009-watchdog-select-k2-restart-by-board.patch"
    command = ["patch", "--batch", "--force", "--fuzz=0", "-p1", "-d", str(source),
               "-i", str(patch)]
    if subprocess.run(command + ["--dry-run", "--reverse"], capture_output=True).returncode:
        subprocess.run(command, check=True, capture_output=True)


def install_board_files(source, destination, policy_header):
    destination.mkdir(exist_ok=True)
    (destination / ".k2-owned").write_text(MARKER + "\n")
    for path in (ROOT / "kernel/drivers").iterdir():
        if path.is_file():
            shutil.copyfile(path, destination / path.name)
    policy_header.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'kernel/drivers/k2-root-policy.h', policy_header)
    panel_header = source / 'include/drm/k2_panel.h'
    panel_header.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'kernel/drivers/k2-panel.h', panel_header)
    for relative, addition in [
        ("drivers/Kconfig", 'source "drivers/k2/Kconfig"'),
        ("drivers/Makefile", "obj-$(CONFIG_K2_BOARD_SUPPORT) += k2/"),
    ]:
        target = source / relative
        text = target.read_text()
        if addition not in text.splitlines():
            target.write_text(text.rstrip() + f"\n\n# {MARKER}\n{addition}\n")


def apply(source):
    makefile = (source / "Makefile").read_text()
    fields = [re.search(rf"^{key}\s*=\s*(\d+)$", makefile, re.M)
              for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL")]
    if not all(fields) or tuple(field.group(1) for field in fields) != tuple(LINUX_VERSION.split(".")):
        raise ValueError(f"The board integration targets Linux {LINUX_VERSION}")
    destination = source / "drivers/k2"
    if destination.exists() and (not (destination / ".k2-owned").is_file() or
                                 (destination / ".k2-owned").read_text() != MARKER + "\n"):
        raise ValueError("Refusing to overwrite an unrecognized drivers/k2 directory")
    policy_header = source / 'include/linux/k2-root-policy.h'
    if policy_header.is_symlink() or (policy_header.exists() and not destination.exists()):
        raise ValueError('Refusing to overwrite an unrecognized root-policy header')
    panel_header = source / 'include/drm/k2_panel.h'
    if panel_header.is_symlink() or (panel_header.exists() and not destination.exists()):
        raise ValueError('Refusing to overwrite an unrecognized K2 panel header')
    # The NVMEM-aware driver must create cpufreq-dt after selecting its profile.
    cpufreq_target = source / "drivers/cpufreq/cpufreq-dt-platdev.c"
    cpufreq_text = cpufreq_target.read_text()
    anchor = "static const struct of_device_id blocklist[] __initconst = {"
    addition = '\n#if IS_ENABLED(CONFIG_K2_BOARD_SUPPORT)\n\t{ .compatible = "creality,k2plus", },\n\t{ .compatible = "creality,k2pro", },\n\t{ .compatible = "creality,k2", },\n#endif'
    previous = addition.replace('\n\t{ .compatible = "creality,k2", },', '')
    for block in (previous, addition):
        cpufreq_text = cpufreq_text.replace(block.replace('CONFIG_K2_BOARD_SUPPORT', 'CONFIG_K2_CPUFREQ'), addition)
    cpufreq_text = cpufreq_text.replace(previous, addition)
    if addition not in cpufreq_text:
        if cpufreq_text.count(anchor) != 1:
            raise ValueError("Unexpected cpufreq platform-device source")
        cpufreq_text = cpufreq_text.replace(anchor, anchor + addition)
    machine_target = source / "arch/arm/mach-sunxi/sunxi.c"
    machine_text = machine_target.read_text()
    machine_anchor = "static const char * const sun8i_board_dt_compat[] = {"
    machine_addition = '\n#ifdef CONFIG_K2_BOARD_SUPPORT\n\t"creality,k2plus",\n\t"creality,k2pro",\n\t"creality,k2",\n#endif'
    machine_text = machine_text.replace(
        machine_addition.replace('\n\t"creality,k2",', ''), machine_addition)
    if machine_addition not in machine_text:
        if machine_text.count(machine_anchor) != 1:
            raise ValueError("Unexpected sunxi machine source")
        machine_text = machine_text.replace(machine_anchor, machine_anchor + machine_addition)
    apply_board_patches(source)
    install_board_files(source, destination, policy_header)

    cpufreq_target.write_text(cpufreq_text)
    machine_target.write_text(machine_text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    apply(args.source.resolve())
