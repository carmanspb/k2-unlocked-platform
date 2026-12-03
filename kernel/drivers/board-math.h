/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef K2_BOARD_MATH_H
#define K2_BOARD_MATH_H
#ifdef __KERNEL__
#include <linux/math64.h>
#include <linux/types.h>
typedef u64 k2_u64;
typedef u32 k2_u32;
#define K2_DIV(a, b) div64_u64((a), (b))
#else
#include <stdint.h>
typedef uint64_t k2_u64;
typedef uint32_t k2_u32;
#define K2_DIV(a, b) ((a) / (b))
#endif

/* The speed cell spans 16 bytes; only its first little-endian word is used. */
static inline int k2_cell_word(const unsigned char *data, unsigned int length,
			      k2_u32 *word)
{
	unsigned int index;

	if (!length || length > 16)
		return -1;
	*word = 0;
	for (index = 0; index < length && index < 4; index++)
		*word |= (k2_u32)data[index] << (index * 8);
	return 0;
}

/* T113 speed/bin selection observed in the reference kernel; no fuse writes. */
static inline unsigned int k2_speed_profile(k2_u32 speed, k2_u32 bin)
{
	if (speed == 0x6000)
		return 0;
	return (bin & 0xe000) ? 2 : 1;
}

/* Limit multiplication before converting nanoseconds into controller ticks. */
static inline int k2_pwm_ticks(k2_u64 rate, k2_u64 period_ns, k2_u64 duty_ns,
			      k2_u32 *prescaler, k2_u32 *period, k2_u32 *duty)
{
	k2_u64 ticks, active, count;
	unsigned int divider;

	if (!rate || !period_ns || duty_ns > period_ns ||
	    period_ns > K2_DIV(65535ULL * 256 * 1000000000ULL, rate))
		return -1;
	ticks = K2_DIV(period_ns * rate, 1000000000ULL);
	active = K2_DIV(duty_ns * rate, 1000000000ULL);
	if (!ticks)
		return -1;
	for (divider = 1; divider <= 256; divider++) {
		count = K2_DIV(ticks, divider);
		if (count && count <= 65535) {
			*prescaler = divider - 1;
			*period = count;
			*duty = K2_DIV(active, divider);
			return 0;
		}
	}
	return -1;
}
#endif
