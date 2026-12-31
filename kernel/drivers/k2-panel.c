// SPDX-License-Identifier: GPL-2.0-only
/* K2 Plus RGB/9-bit control panel and K2 Pro DSI panel integration. */
#include <linux/delay.h>
#include <linux/export.h>
#include <linux/gpio/consumer.h>
#include <linux/init.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <drm/drm_connector.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>
#include <drm/k2_panel.h>
#include <linux/media-bus-format.h>
#include "panel-data.h"
#include "k2-st7701.h"
#include "k2-nv3049.h"

#define NV3049_ID "nv3049_mipi_tjc39_480_800"

/* The shared ARM image preserves the bootloader's chosen bootargs. */
static const struct k2_spi_profile *boot_spi_panel;

static bool boot_nv3049;

static int __init k2_lcm_id(char *id)
{
	boot_spi_panel = k2_find_spi_panel(id);
	boot_nv3049 = !strcmp(id, NV3049_ID);
	return 1;
}
__setup("lcm_id=", k2_lcm_id);

struct k2_panel {
	struct drm_panel panel;
	struct device *dev;
	struct mipi_dsi_device *dsi;
	struct regulator_bulk_data supplies[2];
	unsigned int supply_count;
	struct gpio_desc *reset, *scl, *sda, *cs, *aux;
	struct gpio_desc *secondary_reset;
	bool powered;
	bool nv3049;
	bool stock_rgb;
	const struct k2_spi_profile *spi;
};

static const struct drm_display_mode k2_plus_mode = {
	.clock = 27000,
	.hdisplay = 480, .hsync_start = 520, .hsync_end = 540, .htotal = 540,
	.vdisplay = 800, .vsync_start = 840, .vsync_end = 860, .vtotal = 860,
	.flags = DRM_MODE_FLAG_NHSYNC | DRM_MODE_FLAG_NVSYNC,
};
static const struct drm_display_mode k2_stock_gc9503_rgb_mode = {
	.clock = 25000,
	.hdisplay = 480, .hsync_start = 490, .hsync_end = 500, .htotal = 510,
	.vdisplay = 800, .vsync_start = 820, .vsync_end = 824, .vtotal = 844,
	.flags = DRM_MODE_FLAG_NHSYNC | DRM_MODE_FLAG_NVSYNC,
};
static const struct drm_display_mode k2_lc6_mode = {
	.clock = 30000,
	.hdisplay = 480, .hsync_start = 522, .hsync_end = 534, .htotal = 576,
	.vdisplay = 800, .vsync_start = 860, .vsync_end = 868, .vtotal = 870,
	.flags = DRM_MODE_FLAG_NHSYNC | DRM_MODE_FLAG_NVSYNC,
};
static const struct drm_display_mode k2_pro_mode = {
	.clock = 25000,
	.hdisplay = 480, .hsync_start = 490, .hsync_end = 500, .htotal = 510,
	.vdisplay = 800, .vsync_start = 820, .vsync_end = 824, .vtotal = 844,
};

static struct k2_panel *to_k2_panel(struct drm_panel *panel)
{
	return container_of(panel, struct k2_panel, panel);
}

static void k2_rgb_byte(struct k2_panel *ctx, bool data, u8 value)
{
	unsigned int frame = value | (data ? BIT(8) : 0);
	int bit;

	if (ctx->stock_rgb) {
		gpiod_set_value_cansleep(ctx->scl, 0);
		if (!data) {
			gpiod_set_value_cansleep(ctx->cs, 1);
			udelay(2);
			gpiod_set_value_cansleep(ctx->cs, 0);
			udelay(2);
		}
		for (bit = 8; bit >= 0; bit--) {
			gpiod_set_value_cansleep(ctx->sda, !!(frame & BIT(bit)));
			udelay(2);
			gpiod_set_value_cansleep(ctx->scl, 1);
			udelay(2);
			gpiod_set_value_cansleep(ctx->scl, 0);
			udelay(2);
		}
		return;
	}
	gpiod_set_value_cansleep(ctx->cs, 0);
	for (bit = 8; bit >= 0; bit--) {
		unsigned int delay = ctx->spi ? ctx->spi->half_period_us : 1;

		if (!ctx->spi)
			gpiod_set_value_cansleep(ctx->scl, 0);
		gpiod_set_value_cansleep(ctx->sda, !!(frame & BIT(bit)));
		udelay(delay);
		gpiod_set_value_cansleep(ctx->scl, 1);
		udelay(delay);
		if (ctx->spi)
			gpiod_set_value_cansleep(ctx->scl, 0);
	}
	gpiod_set_value_cansleep(ctx->cs, 1);
}

static int k2_panel_write(struct k2_panel *ctx, const u8 *bytes, size_t count)
{
	size_t i;
	ssize_t ret;

	if (ctx->dsi) {
		ret = mipi_dsi_dcs_write_buffer(ctx->dsi, bytes, count);
		return ret < 0 ? ret : (ret == count ? 0 : -EIO);
	}
	k2_rgb_byte(ctx, false, bytes[0]);
	for (i = 1; i < count; i++)
		k2_rgb_byte(ctx, true, bytes[i]);
	return 0;
}

static int k2_panel_command(struct k2_panel *ctx, u8 command)
{
	return k2_panel_write(ctx, &command, 1);
}

static int k2_rgb_lines_prepare(struct k2_panel *ctx)
{
	int ret;

	ret = gpiod_direction_output(ctx->cs, 1);
	if (!ret)
		ret = gpiod_direction_output(ctx->scl, 1);
	if (!ret)
		ret = gpiod_direction_output(ctx->sda, 1);
	return ret;
}

static int k2_spi_prepare(struct k2_panel *ctx)
{
	int ret;

	if (ctx->spi->commands != k2_lc_commands) {
		ret = gpiod_direction_output(ctx->sda, 1);
		if (!ret)
			ret = gpiod_direction_output(ctx->scl, 1);
		if (!ret)
			ret = gpiod_direction_output(ctx->cs, 1);
		if (ret)
			return ret;
	}
	usleep_range(5000, 6000);
	gpiod_set_value_cansleep(ctx->sda, 0);
	gpiod_set_value_cansleep(ctx->scl, 0);
	if (ctx->spi->settle_ms)
		msleep(ctx->spi->settle_ms);
	return 0;
}

static int k2_nv3049_reset(struct k2_panel *ctx)
{
	int ret;

	gpiod_set_value_cansleep(ctx->reset, 1);
	ret = gpiod_direction_output(ctx->secondary_reset, 1);
	if (ret)
		return ret;
	msleep(10);
	gpiod_set_value_cansleep(ctx->secondary_reset, 0);
	msleep(10);
	gpiod_set_value_cansleep(ctx->secondary_reset, 1);
	msleep(70);
	return 0;
}

/* Both DSI panel variants use PE13 and PD19; their pulse timings differ. */
static int k2_tjc_reset(struct k2_panel *ctx)
{
	int ret;

	msleep(50);
	gpiod_set_value_cansleep(ctx->reset, 0);
	msleep(50);
	gpiod_set_value_cansleep(ctx->reset, 1);
	msleep(20);
	ret = gpiod_direction_output(ctx->secondary_reset, 1);
	if (ret)
		return ret;
	msleep(30);
	gpiod_set_value_cansleep(ctx->secondary_reset, 0);
	msleep(30);
	gpiod_set_value_cansleep(ctx->secondary_reset, 1);
	msleep(150);
	/* Stock waits 10 ms after enabling the DSI clock before commands. */
	msleep(10);
	return 0;
}

static int k2_panel_reset_and_select(struct k2_panel *ctx,
			    const struct k2_panel_command **commands, size_t *count)
{
	int ret;

	if (ctx->nv3049) {
		*commands = k2_nv3049_commands;
		*count = ARRAY_SIZE(k2_nv3049_commands);
		return k2_nv3049_reset(ctx);
	}
	if (ctx->dsi) {
		*commands = k2_pro_commands;
		*count = ARRAY_SIZE(k2_pro_commands);
		return k2_tjc_reset(ctx);
	} else {
		/* The LC variant keeps its existing reset and line setup. */
		if (!ctx->stock_rgb && (!ctx->spi ||
					ctx->spi->commands == k2_lc_commands)) {
			ret = k2_rgb_lines_prepare(ctx);
			if (ret)
				return ret;
		}
		msleep(50);
		gpiod_set_value_cansleep(ctx->reset, 0);
		msleep(50);
		gpiod_set_value_cansleep(ctx->reset, 1);
		msleep(ctx->spi ? 180 : 150);
		if (ctx->spi) {
			ret = k2_spi_prepare(ctx);
			if (ret)
				return ret;
			*commands = ctx->spi->commands;
			*count = ctx->spi->count;
		} else if (ctx->stock_rgb) {
			ret = gpiod_direction_output(ctx->cs, 1);
			if (!ret)
				ret = gpiod_direction_output(ctx->scl, 1);
			if (!ret)
				ret = gpiod_direction_output(ctx->sda, 1);
			if (!ret)
				ret = gpiod_direction_output(ctx->aux, 0);
			if (ret)
				return ret;
			*commands = k2_stock_gc9503_rgb_commands;
			*count = ARRAY_SIZE(k2_stock_gc9503_rgb_commands);
		} else {
			usleep_range(5000, 6000);
			*commands = k2_plus_commands;
			*count = ARRAY_SIZE(k2_plus_commands);
		}
	}
	return 0;
}

static int k2_panel_prepare(struct drm_panel *panel)
{
	struct k2_panel *ctx = to_k2_panel(panel);
	const struct k2_panel_command *commands;
	size_t count, i;
	int ret;

	ret = regulator_bulk_enable(ctx->supply_count, ctx->supplies);
	if (ret)
		return ret;
	ctx->powered = true;
	ret = gpiod_direction_output(ctx->reset, ctx->nv3049 ? 0 : 1);
	if (ret)
		goto fail;
	ret = k2_panel_reset_and_select(ctx, &commands, &count);
	if (ret)
		goto fail;
	for (i = 0; i < count; i++) {
		if (commands[i].count) {
			ret = k2_panel_write(ctx, commands[i].bytes, commands[i].count);
			if (ret)
				goto fail;
		}
		/* GC9503 sleep-out requires a minimum elapsed delay, rather than
		 * a jiffy-based wait.
		 */
		if (commands[i].delay_ms &&
		    (commands[i].delay_ms < 20 ||
		     (!ctx->dsi && !ctx->spi && commands[i].count &&
		      commands[i].bytes[0] == 0x11)))
			usleep_range(commands[i].delay_ms * 1000,
				     commands[i].delay_ms * 1000 + 1000);
		else if (commands[i].delay_ms)
			msleep(commands[i].delay_ms);
	}
	/* NV3049 stock open flow waits another 50 ms before scanout. */
	if (ctx->dsi && ctx->nv3049)
		msleep(50);
	/* TJC stock open flow waits 60 ms after its final display-on delay. */
	else if (ctx->dsi)
		msleep(60);
	/* Stock SPI open flow waits after initialization, before scanout. */
	else if (ctx->spi)
		msleep(200);
	return 0;
fail:
	if (ctx->secondary_reset)
		gpiod_direction_output(ctx->secondary_reset, 0);
	gpiod_set_value_cansleep(ctx->reset, 0);
	regulator_bulk_disable(ctx->supply_count, ctx->supplies);
	ctx->powered = false;
	return ret;
}

static int k2_panel_enable(struct drm_panel *panel)
{
	struct k2_panel *ctx = to_k2_panel(panel);

	const char *id = ctx->dsi ? "st7701_9bit_mipi_tjc_480_800" : "gc9503cv_ue_480_800";
	int ret = 0;

	if (ctx->spi) {
		if (!ctx->powered)
			return -EIO;
		/* Scanout is now enabled; settle it before DRM enables backlight. */
		msleep(150);
		id = ctx->spi->id;
	} else if (ctx->nv3049)
		id = NV3049_ID;
	else if (!ctx->stock_rgb && !ctx->dsi)
		ret = k2_panel_command(ctx, 0x29);
	if (!ret && ctx->powered)
		dev_info(ctx->dev, "k2-panel-enabled=%s\n", id);
	return ret;
}

static int k2_panel_disable(struct drm_panel *panel)
{
	return k2_panel_command(to_k2_panel(panel), 0x28);
}

static int k2_panel_unprepare(struct drm_panel *panel)
{
	struct k2_panel *ctx = to_k2_panel(panel);
	int ret, off_ret;

	if (!ctx->powered)
		return 0;
	ret = k2_panel_command(ctx, 0x10);
	msleep(120);
	if (ctx->secondary_reset) {
		gpiod_set_value_cansleep(ctx->secondary_reset, 0);
		msleep(10);
	}
	gpiod_set_value_cansleep(ctx->reset, 0);
	off_ret = regulator_bulk_disable(ctx->supply_count, ctx->supplies);
	if (!off_ret)
		ctx->powered = false;
	return ret ? ret : off_ret;
}

static int k2_panel_get_modes(struct drm_panel *panel, struct drm_connector *connector)
{
	struct k2_panel *ctx = to_k2_panel(panel);
	struct drm_display_mode *mode;
	u32 bus_format = MEDIA_BUS_FMT_RGB666_1X18;

	const struct drm_display_mode *timing = &k2_plus_mode;

	if (ctx->dsi)
		timing = &k2_pro_mode;
	else if (ctx->spi && ctx->spi->commands == k2_lc6_commands)
		timing = &k2_lc6_mode;
	else if (ctx->stock_rgb || ctx->spi)
		timing = &k2_stock_gc9503_rgb_mode;
	mode = drm_mode_duplicate(connector->dev, timing);
	if (!mode)
		return -ENOMEM;
	mode->type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED;
	drm_mode_set_name(mode);
	drm_mode_probed_add(connector, mode);
	if (ctx->dsi) {
		/* Stock TJC dithers RGB888 to the panel's six-bit color depth. */
		connector->display_info.bpc = ctx->nv3049 ? 8 : 6;
		connector->display_info.width_mm = 52;
		connector->display_info.height_mm = 86;
	} else {
		connector->display_info.bpc = 6;
		connector->display_info.width_mm = 56;
		connector->display_info.height_mm = 93;
		connector->display_info.bus_flags = DRM_BUS_FLAG_DE_HIGH | DRM_BUS_FLAG_PIXDATA_DRIVE_NEGEDGE;
		drm_display_info_set_bus_formats(&connector->display_info, &bus_format, 1);
	}
	return 1;
}

static const struct drm_panel_funcs k2_panel_funcs = {
	.prepare = k2_panel_prepare, .unprepare = k2_panel_unprepare,
	.enable = k2_panel_enable, .disable = k2_panel_disable,
	.get_modes = k2_panel_get_modes,
};

bool k2_panel_uses_spi_open_flow(struct drm_panel *panel)
{
	return panel && panel->funcs == &k2_panel_funcs &&
		to_k2_panel(panel)->spi;
}
EXPORT_SYMBOL_GPL(k2_panel_uses_spi_open_flow);

static int k2_panel_probe(struct device *dev, struct mipi_dsi_device *dsi)
{
	struct k2_panel *ctx;
	int ret;

	ctx = devm_kzalloc(dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;
	ctx->dev = dev;
	ctx->dsi = dsi;
	ctx->stock_rgb = of_property_read_bool(dev->of_node, "creality,stock-gc9503-rgb");
	if (ctx->stock_rgb && dsi)
		return -EINVAL;
	if (!dsi && !ctx->stock_rgb)
		ctx->spi = boot_spi_panel;
	ctx->nv3049 = dsi && boot_nv3049;
	if (dsi) {
		/* Preserve the existing DT property name for the shared reset. */
		ctx->secondary_reset = devm_gpiod_get(dev, "nv-reset", GPIOD_ASIS);
		if (IS_ERR(ctx->secondary_reset))
			return PTR_ERR(ctx->secondary_reset);
	}
	ctx->supply_count = dsi ? 2 : 1;
	ctx->supplies[0].supply = dsi ? "VCC" : "power";
	ctx->supplies[1].supply = "IOVCC";
	ret = devm_regulator_bulk_get(dev, ctx->supply_count, ctx->supplies);
	if (ret)
		return dev_err_probe(dev, ret, "Panel supplies unavailable\n");
	ctx->reset = devm_gpiod_get(dev, "reset", GPIOD_ASIS);
	if (IS_ERR(ctx->reset))
		return PTR_ERR(ctx->reset);
	if (!dsi) {
		ctx->scl = devm_gpiod_get(dev, "spi-scl", GPIOD_ASIS);
		if (IS_ERR(ctx->scl))
			return PTR_ERR(ctx->scl);
		ctx->sda = devm_gpiod_get(dev, "spi-sda", GPIOD_ASIS);
		if (IS_ERR(ctx->sda))
			return PTR_ERR(ctx->sda);
		ctx->cs = devm_gpiod_get(dev, "spi-cs", GPIOD_ASIS);
		if (IS_ERR(ctx->cs))
			return PTR_ERR(ctx->cs);
		/* Stock GC9503 uses this line; the reference profile only reserves it. */
		ctx->aux = devm_gpiod_get(dev, "aux", GPIOD_ASIS);
		if (IS_ERR(ctx->aux))
			return PTR_ERR(ctx->aux);
	}
	drm_panel_init(&ctx->panel, dev, &k2_panel_funcs,
		       dsi ? DRM_MODE_CONNECTOR_DSI : DRM_MODE_CONNECTOR_DPI);
	ctx->panel.prepare_prev_first = dsi != NULL;
	ret = drm_panel_of_backlight(&ctx->panel);
	if (ret)
		return ret;
	dev_set_drvdata(dev, ctx);
	drm_panel_add(&ctx->panel);
	return 0;
}

static int k2_dpi_probe(struct platform_device *pdev)
{
	return k2_panel_probe(&pdev->dev, NULL);
}
static void k2_panel_remove(struct device *dev)
{
	struct k2_panel *ctx = dev_get_drvdata(dev);

	drm_panel_disable(&ctx->panel);
	drm_panel_unprepare(&ctx->panel);
	drm_panel_remove(&ctx->panel);
}
static void k2_dpi_remove(struct platform_device *pdev)
{
	k2_panel_remove(&pdev->dev);
}
static int k2_dsi_probe(struct mipi_dsi_device *dsi)
{
	int ret;

	dsi->lanes = 2;
	dsi->format = MIPI_DSI_FMT_RGB888;
	/* Stock TJC and NV3049 use non-burst video (lcd_dsi_if=0). */
	dsi->mode_flags = MIPI_DSI_MODE_VIDEO | MIPI_DSI_MODE_LPM |
		MIPI_DSI_CLOCK_NON_CONTINUOUS;
	ret = k2_panel_probe(&dsi->dev, dsi);
	if (ret)
		return ret;
	ret = mipi_dsi_attach(dsi);
	if (ret)
		k2_panel_remove(&dsi->dev);
	return ret;
}
static void k2_dsi_remove(struct mipi_dsi_device *dsi)
{
	k2_panel_remove(&dsi->dev);
	mipi_dsi_detach(dsi);
}
static const struct of_device_id k2_dpi_match[] = {
	{ .compatible = "creality,k2plus-panel" }, {}
};
static const struct of_device_id k2_dsi_match[] = {
	{ .compatible = "creality,k2pro-panel" }, {}
};
static struct platform_driver k2_dpi_driver = {
	.probe = k2_dpi_probe, .remove = k2_dpi_remove,
	.driver = { .name = "k2-plus-panel", .of_match_table = k2_dpi_match },
};
static struct mipi_dsi_driver k2_dsi_driver = {
	.probe = k2_dsi_probe, .remove = k2_dsi_remove,
	.driver = { .name = "k2-pro-panel", .of_match_table = k2_dsi_match },
};
static int __init k2_panels_init(void)
{
	int ret = platform_driver_register(&k2_dpi_driver);

	if (ret)
		return ret;
	ret = mipi_dsi_driver_register(&k2_dsi_driver);
	if (ret)
		platform_driver_unregister(&k2_dpi_driver);
	return ret;
}
device_initcall(k2_panels_init);
