/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _DRM_K2_PANEL_H_
#define _DRM_K2_PANEL_H_

#include <linux/kconfig.h>
#include <linux/types.h>

struct drm_panel;

#if IS_ENABLED(CONFIG_K2_PANEL)
bool k2_panel_uses_spi_open_flow(struct drm_panel *panel);
#else
static inline bool k2_panel_uses_spi_open_flow(struct drm_panel *panel)
{
	return false;
}
#endif
#endif
