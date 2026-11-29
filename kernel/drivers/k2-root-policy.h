/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef K2_ROOT_POLICY_H
#define K2_ROOT_POLICY_H

#ifdef __KERNEL__
#include <linux/string.h>
#else
#include <string.h>
#endif

#define K2_MINIMAL_INIT "/usr/sbin/k2-minimal-init"

static inline int k2_minimal_init_allowed(const char *command)
{
	return command && !strcmp(command, K2_MINIMAL_INIT);
}

static inline int k2_minimal_root_allowed(int plus, int vm, unsigned int major,
		unsigned int minor, const char *name, int readonly, const char *fstype)
{
	if (!readonly || !fstype || strcmp(fstype, "squashfs") || !name)
		return 0;
	if (plus)
		return major == 179 && minor == 7 && !strcmp(name, "/dev/mmcblk0p7");
	/* Disposable QEMU roots only; this branch does not qualify other boards. */
	if (vm)
		return (!strcmp(name, "/dev/vda") && minor == 0) ||
		       (!strcmp(name, "/dev/vda7") && minor == 7);
	return 0;
}

#endif
