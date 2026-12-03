# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boot arguments shared by the developer kernel and bundle tools."""
# SPDX-License-Identifier: GPL-2.0-only

ROOT_PARTITIONS = {'A': 6, 'B': 7}


def command_line(candidate_slot):
    partition = ROOT_PARTITIONS[candidate_slot]
    return (f'console=ttyS0,115200 root=/dev/mmcblk0p{partition} rootfstype=ext4 rw '
            'init=/sbin/init rootwait panic=0')
