"""Verify the actual PWM apply path preserves the paired CPU regulator."""
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DRIVER = ROOT / 'kernel/drivers/k2-pwm.c'


HARNESS_PREFIX = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>
#include "board-math.h"
typedef uint32_t u32;
typedef uint64_t u64;
#define __iomem
#define BIT(x) (1U << (x))
#define NSEC_PER_SEC 1000000000ULL
#define PWM_POLARITY_NORMAL 0
#define PWM_POLARITY_INVERSED 1
#define CONFIG_K2_PWM_BACKLIGHT_ONLY 0
#define IS_ENABLED(x) (x)
struct clk { u64 rate; };
struct mutex { bool locked; };
struct pwm_chip { void *data; };
struct pwm_device { unsigned int hwpwm; };
struct pwm_state { bool enabled; u64 period, duty_cycle; int polarity; };
#define pwmchip_get_drvdata(chip) ((chip)->data)
#define clk_get_rate(clk) ((clk)->rate)
static void mutex_lock(struct mutex *l) { assert(!l->locked); l->locked = true; }
static void mutex_unlock(struct mutex *l) { assert(l->locked); l->locked = false; }
static u64 mul_u64_u64_div_u64(u64 a, u64 b, u64 c) {
    return (u64)(((__uint128_t)a * b) / c);
}
static u32 registers[0x200 / 4], writes[0x200 / 4];
static u32 readl(void *addr) { return *(u32 *)addr; }
static void writel(u32 value, void *addr) {
    writes[(u32 *)addr - registers]++;
    *(u32 *)addr = value;
}
'''
HARNESS_SUFFIX = r'''
int main(void) {
    struct clk clk = {24000000};
    struct k2_pwm data = {registers, &clk, {false}};
    struct pwm_chip chip = {&data};
    struct pwm_device bell = {6}, cpu = {7};
    struct pwm_state tone = {true, 250000, 125000, PWM_POLARITY_NORMAL};
    struct pwm_state rail_before = {}, rail_after = {};
    for (unsigned int divisor = 0; divisor < 5; divisor++) {
        memset(registers, 0, sizeof(registers));
        memset(writes, 0, sizeof(writes));
        registers[K2_PAIR(7)/4] = divisor;
        registers[K2_CONTROL(7)/4] = 0;
        registers[K2_PERIOD(7)/4] = ((120U - 1) << 16) | 65U;
        registers[K2_ENABLE/4] = registers[K2_GATE/4] = BIT(7) | BIT(5);
        assert(!k2_pwm_request(&chip, &bell));
        assert(!k2_pwm_get_state(&chip, &cpu, &rail_before));
        /* Upstream beeper probe turns it off before registering EV_SND. */
        tone.enabled = false;
        assert(!k2_pwm_apply(&chip, &bell, &tone));
        for (int i = 0; i < 2; i++) {
            tone.enabled = true;
            assert(!k2_pwm_apply(&chip, &bell, &tone));
            assert(registers[K2_ENABLE/4] == (BIT(7) | BIT(6) | BIT(5)));
            assert(registers[K2_GATE/4] == (BIT(7) | BIT(6) | BIT(5)));
            assert(!k2_pwm_get_state(&chip, &bell, &rail_after));
            assert(rail_after.enabled && rail_after.period == 250000 &&
                   rail_after.duty_cycle <= 125000 &&
                   125000 - rail_after.duty_cycle < (NSEC_PER_SEC << divisor) / clk.rate + 1);
            tone.enabled = false;
            assert(!k2_pwm_apply(&chip, &bell, &tone));
            assert(registers[K2_ENABLE/4] == (BIT(7) | BIT(5)));
            assert(registers[K2_GATE/4] == (BIT(7) | BIT(5)));
        }
        assert(!writes[K2_PAIR(7)/4] && !writes[K2_CONTROL(7)/4] &&
               !writes[K2_PERIOD(7)/4]);
        assert(!k2_pwm_get_state(&chip, &cpu, &rail_after));
        assert(rail_after.enabled && rail_after.period == rail_before.period &&
               rail_after.duty_cycle == rail_before.duty_cycle &&
               rail_after.polarity == rail_before.polarity);
        /* An unsupported shared clock must fail without new MMIO writes. */
        registers[K2_PAIR(7)/4] |= BIT(7);
        memset(writes, 0, sizeof(writes));
        tone.enabled = true;
        assert(k2_pwm_apply(&chip, &bell, &tone) == -EOPNOTSUPP);
        for (unsigned int i = 0; i < sizeof(writes)/sizeof(writes[0]); i++)
            assert(!writes[i]);
    }
    return 0;
}
'''


class BeeperPWM(unittest.TestCase):
    def test_channel_six_never_writes_cpu_timing_or_shared_clocks(self):
        # Compile the existing driver functions with an in-memory MMIO bank.
        # No register model or replacement implementation of the apply logic.
        source = DRIVER.read_text()
        body = source[source.index('#define K2_PAIR'):source.index('static const struct pwm_ops')]
        harness = HARNESS_PREFIX + body + HARNESS_SUFFIX
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / 'pwm.c'
            exe = pathlib.Path(tmp) / 'pwm'
            src.write_text(harness)
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                            '-I', str(DRIVER.parent), str(src), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)
