// SPDX-License-Identifier: GPL-2.0-only
/* D1/T113 PWM integration for the K2 backlight and CPU regulator. */
#include <linux/bitfield.h>
#include <linux/clk.h>
#include <linux/io.h>
#include <linux/platform_device.h>
#include <linux/of.h>
#include <linux/pwm.h>
#include <linux/reset.h>
#include <linux/mutex.h>
#include "board-math.h"

#define K2_PAIR(ch) (0x20 + ((ch) / 2) * 4)
#define K2_GATE 0x40
#define K2_ENABLE 0x80
#define K2_CONTROL(ch) (0x100 + (ch) * 0x20)
#define K2_PERIOD(ch) (0x104 + (ch) * 0x20)
#define K2_ACTIVE_HIGH BIT(8)
#define K2_PULSE_MODE BIT(9)

struct k2_pwm {
	void __iomem *base;
	struct clk *mod;
	struct mutex lock;
};

static bool k2_pwm_channel_allowed(const struct pwm_device *pwm)
{
	return !IS_ENABLED(CONFIG_K2_PWM_BACKLIGHT_ONLY) || pwm->hwpwm == 5;
}

static int k2_pwm_request(struct pwm_chip *chip, struct pwm_device *pwm)
{
	return k2_pwm_channel_allowed(pwm) ? 0 : -EPERM;
}

static int k2_pwm_read(struct pwm_chip *chip, struct pwm_device *pwm,
		       struct pwm_state *state)
{
	struct k2_pwm *priv = pwmchip_get_drvdata(chip);
	unsigned int channel = pwm->hwpwm;
	u32 pair, control, period;
	u64 rate, divisor;

	if (!k2_pwm_channel_allowed(pwm))
		return -EPERM;
	pair = readl(priv->base + K2_PAIR(channel));
	control = readl(priv->base + K2_CONTROL(channel));
	period = readl(priv->base + K2_PERIOD(channel));
	rate = clk_get_rate(priv->mod);
	divisor = (1U << (pair & 15)) * ((control & 255) + 1);

	state->enabled = !!(readl(priv->base + K2_ENABLE) &
			     readl(priv->base + K2_GATE) & BIT(channel));
	/* Never guess an APB-selected clock while controlling CPU voltage. */
	if (!rate || ((pair >> 7) & 3))
		return -EOPNOTSUPP;
	state->period = mul_u64_u64_div_u64((period >> 16) + 1ULL, divisor * NSEC_PER_SEC, rate);
	state->duty_cycle = mul_u64_u64_div_u64(period & 65535ULL, divisor * NSEC_PER_SEC, rate);
	state->polarity = control & K2_ACTIVE_HIGH ? PWM_POLARITY_NORMAL : PWM_POLARITY_INVERSED;
	return 0;
}

static int k2_pwm_get_state(struct pwm_chip *chip, struct pwm_device *pwm,
			   struct pwm_state *state)
{
	struct k2_pwm *priv = pwmchip_get_drvdata(chip);
	int ret;

	mutex_lock(&priv->lock);
	ret = k2_pwm_read(chip, pwm, state);
	mutex_unlock(&priv->lock);
	return ret;
}

static int k2_pwm_enable_locked(struct pwm_chip *chip, struct pwm_device *pwm,
				 const struct pwm_state *state)
{
	struct k2_pwm *priv = pwmchip_get_drvdata(chip);
	struct pwm_state existing = {};
	unsigned int channel = pwm->hwpwm;
	u32 control, packed, prescaler, entire, active, pair;
	u64 rate;
	int ret;

	ret = k2_pwm_read(chip, pwm, &existing);
	if (ret)
		return ret;
	if (!state->period || state->duty_cycle > state->period) {
		ret = -EINVAL;
		return ret;
	}
	control = readl(priv->base + K2_CONTROL(channel));
	packed = readl(priv->base + K2_PERIOD(channel));
	if (existing.enabled) {
		/* Keep running regulator timing and shared pair clocks unchanged. */
		if (state->period != existing.period || state->polarity != existing.polarity) {
			ret = -EBUSY;
			return ret;
		}
		entire = (packed >> 16) + 1;
		active = mul_u64_u64_div_u64(state->duty_cycle, entire, state->period);
		if (active > 65535) {
			ret = -ERANGE;
			return ret;
		}
	} else {
		pair = readl(priv->base + K2_PAIR(channel));
		rate = clk_get_rate(priv->mod) >> (pair & 15);
		if (k2_pwm_ticks(rate, state->period, state->duty_cycle,
				 &prescaler, &entire, &active)) {
			ret = -ERANGE;
			return ret;
		}
		control &= ~(255 | K2_ACTIVE_HIGH | K2_PULSE_MODE);
		control |= prescaler;
		if (state->polarity == PWM_POLARITY_NORMAL)
			control |= K2_ACTIVE_HIGH;
		writel(control, priv->base + K2_CONTROL(channel));
	}
	writel(((entire - 1) << 16) | active, priv->base + K2_PERIOD(channel));
	writel(readl(priv->base + K2_GATE) | BIT(channel), priv->base + K2_GATE);
	writel(readl(priv->base + K2_ENABLE) | BIT(channel), priv->base + K2_ENABLE);
	return 0;
}

static int k2_pwm_apply(struct pwm_chip *chip, struct pwm_device *pwm,
			const struct pwm_state *state)
{
	struct k2_pwm *priv = pwmchip_get_drvdata(chip);
	unsigned int channel = pwm->hwpwm;
	int ret = 0;

	if (!k2_pwm_channel_allowed(pwm))
		return -EPERM;
	mutex_lock(&priv->lock);
	if (!state->enabled) {
		writel(readl(priv->base + K2_ENABLE) & ~BIT(channel), priv->base + K2_ENABLE);
		writel(readl(priv->base + K2_GATE) & ~BIT(channel), priv->base + K2_GATE);
		goto done;
	}
	ret = k2_pwm_enable_locked(chip, pwm, state);
done:
	mutex_unlock(&priv->lock);
	return ret;
}

static const struct pwm_ops k2_pwm_ops = {
	.request = k2_pwm_request,
	.apply = k2_pwm_apply,
	.get_state = k2_pwm_get_state,
};

static int k2_pwm_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct pwm_chip *chip;
	struct k2_pwm *priv;
	struct clk *bus;
	struct reset_control *reset;
	int ret;

	if (!of_machine_is_compatible("creality,k2plus") &&
	    !of_machine_is_compatible("creality,k2pro") &&
	    !of_machine_is_compatible("creality,k2"))
		return -ENODEV;
	if (IS_ENABLED(CONFIG_K2_PWM_BACKLIGHT_ONLY) &&
	    !of_machine_is_compatible("creality,k2plus"))
		return -ENODEV;
	chip = devm_pwmchip_alloc(dev, 8, sizeof(*priv));
	if (IS_ERR(chip))
		return PTR_ERR(chip);
	priv = pwmchip_get_drvdata(chip);
	mutex_init(&priv->lock);
	priv->base = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(priv->base))
		return PTR_ERR(priv->base);
	bus = devm_clk_get_enabled(dev, "bus");
	if (IS_ERR(bus))
		return dev_err_probe(dev, PTR_ERR(bus), "PWM bus clock unavailable\n");
	priv->mod = devm_clk_get_enabled(dev, "mod");
	if (IS_ERR(priv->mod))
		return dev_err_probe(dev, PTR_ERR(priv->mod), "PWM source clock unavailable\n");
	reset = devm_reset_control_get_exclusive(dev, NULL);
	if (IS_ERR(reset))
		return PTR_ERR(reset);
	if (IS_ENABLED(CONFIG_K2_PWM_BACKLIGHT_ONLY)) {
		ret = reset_control_status(reset);
		if (ret < 0)
			return ret;
		if (ret)
			return -EBUSY;
	} else {
		ret = reset_control_deassert(reset);
		if (ret)
			return ret;
	}
	/* Never reset, reprogram pair clocks, or clear boot-enabled channels. */
	chip->ops = &k2_pwm_ops;
	return devm_pwmchip_add(dev, chip);
}

static const struct of_device_id k2_pwm_match[] = {
	{ .compatible = "allwinner,sun20i-d1-pwm" },
	{}
};
static struct platform_driver k2_pwm_driver = {
	.probe = k2_pwm_probe,
	.driver = {
		.name = "k2-d1-pwm",
		.of_match_table = k2_pwm_match,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(k2_pwm_driver);
