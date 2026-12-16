/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Allwinner G2D mixer register map; adapted for the T113 top block.
 * Source: https://github.com/YuzukiHD/linux-mainline/tree/19af183557d96c176fa37cbb3788a089c1129dfd/drivers/media/platform/sunxi/sun252i-g2d
 *
 * The block is programmed through a register command queue (RCQ): a list of
 * { memory block, register offset, length } entries that the hardware copies
 * into its register file before it runs. Only the control registers at the
 * top are written by the CPU.
 */

#ifndef K2_G2D_H_
#define K2_G2D_H_

#define G2D_T113_SCLK 0x000
#define G2D_T113_HCLK 0x004
#define G2D_T113_RESET 0x008
#define G2D_MIXER_CTRL 0x100
#define G2D_MIXER_IRQ 0x104

#include <linux/bits.h>
#include <linux/types.h>

#define G2D_VSU_PHASES	  32
#define G2D_VSU_COEF_SETS 16
#define G2D_CSC_WORDS	  12

extern const u32 k2_g2d_coef_lanczos[G2D_VSU_COEF_SETS][G2D_VSU_PHASES];
extern const u32 k2_g2d_coef_linear[G2D_VSU_PHASES];
extern const u32 k2_g2d_csc_601[2][G2D_CSC_WORDS];
extern const u32 k2_g2d_csc_709[2][G2D_CSC_WORDS];

/* T113 command queue controls. Mixer block offsets below are shared. */
#define G2D_RCQ_IRQ_ENABLE 0x020
#define G2D_RCQ_STATUS 0x024
#define G2D_RCQ_UPDATE 0x028
#define G2D_RCQ_HEAD_LOW 0x02c
#define G2D_RCQ_HEAD_HIGH 0x030
#define G2D_RCQ_HEAD_LENGTH 0x034

/* V0: video overlay (scalable, YUV capable) */
#define G2D_V0	    0x0800
#define G2D_V0_SIZE 0x40
/* UI overlays */
#define G2D_UI(index)   (0x1000 + 0x800 * (index))
#define G2D_UI_SIZE 0x20

/* overlay registers, V0 and UI share the leading ones */
#define G2D_OVL_ATTR		     0x00
#define G2D_OVL_ATTR_EN		     BIT(0)
#define G2D_OVL_ATTR_ALPHA_MODE_MASK GENMASK(2, 1)
#define G2D_OVL_ATTR_FILL_EN	     BIT(4)
#define G2D_OVL_ATTR_FORMAT_MASK     GENMASK(13, 8)
#define G2D_OVL_ATTR_PREMUL	     BIT(16)
#define G2D_OVL_ATTR_ALPHA_MASK	     GENMASK(31, 24)
#define G2D_OVL_MEM_SIZE	     0x04 /* (h - 1) << 16 | (w - 1) */
#define G2D_OVL_COOR		     0x08
#define G2D_OVL_PITCH0		     0x0c
/* V0 */
#define G2D_V0_PITCH1	 0x10
#define G2D_V0_PITCH2	 0x14
#define G2D_V0_ADDR(plane)	 (0x18 + 4 * (plane))
#define G2D_V0_FILL	 0x24
#define G2D_V0_ADDR_HIGH 0x28
#define G2D_V0_WIN_SIZE	 0x2c
#define G2D_V0_HDS0	 0x30 /* coarse down sampling */
#define G2D_V0_HDS1	 0x34
#define G2D_V0_VDS0	 0x38
#define G2D_V0_VDS1	 0x3c
/* UI */
#define G2D_UI_ADDR	 0x10
#define G2D_UI_FILL	 0x14
#define G2D_UI_ADDR_HIGH 0x18
#define G2D_UI_WIN_SIZE	 0x1c

/* blender */
#define G2D_BLD		      0x0400
#define G2D_BLD_SIZE	      0x1a0
#define G2D_BLD_EN	      0x00
#define G2D_BLD_EN_P0_FILL    BIT(0)
#define G2D_BLD_EN_P1_FILL    BIT(1)
#define G2D_BLD_EN_P0	      BIT(8)
#define G2D_BLD_EN_P1	      BIT(9)
#define G2D_BLD_FILL_COLOR(plane) (0x10 + 4 * (plane))
#define G2D_BLD_PIPE_SIZE(plane)  (0x20 + 4 * (plane))
#define G2D_BLD_PIPE_COOR(plane)  (0x30 + 4 * (plane))
#define G2D_BLD_PREMUL	      0x40
#define G2D_BLD_BKCOLOR	      0x44
#define G2D_BLD_OUT_SIZE      0x48
#define G2D_BLD_CTRL	      0x4c
#define G2D_BLD_CK	      0x50
#define G2D_BLD_CK_EN	      BIT(0)
#define G2D_BLD_CK_DIR_MASK   GENMASK(2, 1)
#define G2D_BLD_CK_CFG	      0x54
#define G2D_BLD_CK_MAX	      0x58
#define G2D_BLD_CK_MIN	      0x5c
#define G2D_BLD_OUT_COLOR     0x60
#define G2D_BLD_OUT_PREMUL    BIT(0)
#define G2D_BLD_ALPHA_LIMITED_YUV	      BIT(1)
#define G2D_BLD_ROP_CTRL      0x80
#define G2D_BLD_ROP_INDEX0    0x84
#define G2D_BLD_CSC_CTRL      0x100
#define G2D_BLD_CSC_EN(index)     BIT(index)
#define G2D_BLD_CSC(index)	      (0x110 + 0x30 * (index))

/* write back */
#define G2D_WB			0x3000
#define G2D_WB_SIZE		0x2c
#define G2D_WB_ATTR		0x00
#define G2D_WB_ATTR_FORMAT_MASK GENMASK(5, 0)
#define G2D_WB_DATA_SIZE	0x04
#define G2D_WB_PITCH(plane)		(0x08 + 4 * (plane))
#define G2D_WB_ADDR(plane)		(0x14 + 8 * (plane))
#define G2D_WB_ADDR_HIGH(plane)	(0x18 + 8 * (plane))

/* video scaler */
#define G2D_VSU			   0x8000
#define G2D_VSU_SIZE		   0x480
#define G2D_VSU_CTRL		   0x00
#define G2D_VSU_CTRL_EN		   BIT(0)
#define G2D_VSU_CTRL_COEF_ACCESS   BIT(8)
#define G2D_VSU_CTRL_FILTER_PLANAR BIT(16)
#define G2D_VSU_OUT_SIZE	   0x40
#define G2D_VSU_GLB_ALPHA	   0x44
#define G2D_VSU_Y_SIZE		   0x80
#define G2D_VSU_Y_HSTEP		   0x88
#define G2D_VSU_Y_VSTEP		   0x8c
#define G2D_VSU_Y_HPHASE	   0x90
#define G2D_VSU_Y_VPHASE	   0x98
#define G2D_VSU_C_SIZE		   0xc0
#define G2D_VSU_C_HSTEP		   0xc8
#define G2D_VSU_C_VSTEP		   0xcc
#define G2D_VSU_C_HPHASE	   0xd0
#define G2D_VSU_C_VPHASE	   0xd8
#define G2D_VSU_Y_HCOEF		   0x200
#define G2D_VSU_Y_VCOEF		   0x300
#define G2D_VSU_C_HCOEF		   0x400

/* width/height field pair shared by the size registers (value = size - 1) */
#define G2D_SIZE(width, height) ((((height) - 1) << 16) | ((width) - 1))

#endif /* K2_G2D_H_ */
