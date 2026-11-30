"""Boot arguments shared by the developer kernel and bundle tools."""
# SPDX-License-Identifier: GPL-2.0-only

ARGS = ('console=ttyS0,115200 root=/dev/mmcblk0p7 rootfstype=ext4 rw '
        'init=/sbin/init rootwait panic=0')
