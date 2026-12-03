/* SPDX-License-Identifier: GPL-3.0-only */
/* Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com */
/* Source: https://github.com/carmanspb/k2-unlocked-platform */
/* Landscape UI on the qualified 480x800 native framebuffer. */
#define K2_SPLASH_BYTES (800U*480U*3U)

static int ui_map(int x,int y,int clockwise,unsigned *nx,unsigned *ny) {
    if(x<0 || x>=800 || y<0 || y>=480)return -1;
    *nx=clockwise?479U-(unsigned)y:(unsigned)y;
    *ny=clockwise?(unsigned)x:799U-(unsigned)x;
    return 0;
}
static void ui_pixel(unsigned char *out,const struct fb_var_screeninfo *v,
                     const struct fb_fix_screeninfo *f,int clockwise,int x,int y,
                     unsigned r,unsigned g,unsigned b) {
    unsigned nx,ny;
    if(ui_map(x,y,clockwise,&nx,&ny))return;
    uint32_t pixel=(r<<v->red.offset)|(g<<v->green.offset)|(b<<v->blue.offset);
    memcpy(out+(size_t)ny*f->line_length+nx*4,&pixel,4);
}
#include "screen-font.h"
static void ui_text_weight(unsigned char *out,const struct fb_var_screeninfo *v,
                           const struct fb_fix_screeninfo *f,int clockwise,int y,
                           const char *text,int bold) {
    unsigned width=0;
    for(const char *c=text;*c;c++)for(unsigned n=0;n<sizeof(ui_glyphs)/sizeof(ui_glyphs[0]);n++)
        if(ui_glyphs[n].code==(unsigned char)*c)width+=ui_glyphs[n].advance;
    int x=(800-(int)width)/2;
    for(;*text;text++)for(unsigned n=0;n<sizeof(ui_glyphs)/sizeof(ui_glyphs[0]);n++) {
        const struct ui_glyph *glyph=&ui_glyphs[n];
        if(glyph->code!=(unsigned char)*text)continue;
        for(unsigned row=0;row<36;row++)for(unsigned col=0;col<32;col++) {
            unsigned alpha=glyph->pixels[row*32+col];
            if(alpha) {
                unsigned r=(235*alpha+7*(255-alpha))/255;
                unsigned g=(238*alpha+9*(255-alpha))/255;
                unsigned b=(242*alpha+11*(255-alpha))/255;
                ui_pixel(out,v,f,clockwise,x+(int)col,y+(int)row,r,g,b);
                if(bold)ui_pixel(out,v,f,clockwise,x+(int)col+1,y+(int)row,r,g,b);
            }
        }
        x+=glyph->advance;break;
    }
}
static void ui_text(unsigned char *out,const struct fb_var_screeninfo *v,
                    const struct fb_fix_screeninfo *f,int clockwise,int y,const char *text) {
    ui_text_weight(out,v,f,clockwise,y,text,0);
}
static const char *ui_stage_text(const char *stage) {
    if(!strcmp(stage,"wifi"))return "Checking Wi-Fi";
    if(!strcmp(stage,"camera"))return "Checking camera";
    if(!strcmp(stage,"ready"))return "Starting checks automatically";
    if(!strcmp(stage,"checking"))return "Checking printer hardware";
    if(!strcmp(stage,"kernelcheck"))return "Checking kernel and device tree";
    if(!strcmp(stage,"rootmounted"))return "Test filesystem mounted";
    if(!strcmp(stage,"internet"))return "Checking internet access";
    if(!strcmp(stage,"display"))return "Preparing screen and touch checks";
    if(!strcmp(stage,"touchdetect"))return "Checking for touchscreen input";
    if(!strcmp(stage,"udiskcheck"))return "Checking UDISK read-only mount";
    if(!strcmp(stage,"gathering"))return "Gathering system details and kernel logs";
    if(!strcmp(stage,"saving"))return "Saving results";
    if(!strcmp(stage,"returning"))return "Returning to original firmware";
    if(!strcmp(stage,"failed"))return "Check failed";
    if(!strcmp(stage,"logcontinue"))return "Continuing compatibility checks";
    if(!strcmp(stage,"logreturn"))return "Returning to Creality";
    if(!strcmp(stage,"logstopped"))return "Power cycle to return to Creality";
    if(!strcmp(stage,"trialstopped"))return "Check stopped. Power cycle to return";
    return "Kernel compatibility test";
}
static const char *ui_evidence_detail(const char *detail) {
    if(!strcmp(detail,"journal"))return "UDISK journal recovery required";
    if(!strcmp(detail,"device"))return "Expected UDISK device unavailable";
    if(!strcmp(detail,"protection"))return "Could not protect printer storage";
    if(!strcmp(detail,"inspect"))return "Could not mount UDISK read-only";
    if(!strcmp(detail,"writable"))return "Could not mount UDISK for logging";
    if(!strcmp(detail,"space"))return "Not enough free space on UDISK";
    if(!strcmp(detail,"folder"))return "Could not verify the evidence folder";
    if(!strcmp(detail,"write"))return "Could not write the evidence file";
    if(!strcmp(detail,"timeout"))return "Saving startup evidence timed out";
    return "Could not save startup evidence";
}
static void ui_splash(unsigned char *out,const struct fb_var_screeninfo *v,
                      const struct fb_fix_screeninfo *f,const unsigned char *rgb,int clockwise,
                      const char *stage,const char *detail) {
    for(unsigned y=0;y<480;y++)for(unsigned x=0;x<800;x++) {
        const unsigned char *p=rgb+((size_t)y*800+x)*3;
        /* Runtime status overlay; the supplied artwork stays unchanged. */
        if(y>=(detail?398:410))ui_pixel(out,v,f,clockwise,(int)x,(int)y,7,9,11);
        else ui_pixel(out,v,f,clockwise,(int)x,(int)y,p[0],p[1],p[2]);
    }
#ifdef K2_SPLASH_ONLY
    const char *heading = (!strcmp(stage,"logstopped") || !strcmp(stage,"trialstopped"))
        ? "Compatibility test stopped" : "Compatibility test in progress";
    ui_text_weight(out,v,f,clockwise,338,heading,1);
#endif
    if(detail)ui_text(out,v,f,clockwise,399,ui_evidence_detail(detail));
    ui_text(out,v,f,clockwise,detail?438:420,ui_stage_text(stage));
}
static void ui_target(unsigned char *out,const struct fb_var_screeninfo *v,
                      const struct fb_fix_screeninfo *f,int clockwise,
                      unsigned x,unsigned y,unsigned number) {
    for(unsigned row=0;row<480;row++)for(unsigned col=0;col<800;col++) {
        int dx=(int)col-(int)x,dy=(int)row-(int)y;
        unsigned radius=(unsigned)(dx*dx+dy*dy);
        int lit=(radius>=700 && radius<=1000) || (abs(dx)<2 && abs(dy)<20) || (abs(dy)<2 && abs(dx)<20);
        ui_pixel(out,v,f,clockwise,(int)col,(int)row,lit?255:7,lit?220:9,lit?0:11);
    }
    char label[]="Tap the target 1";
    label[sizeof(label)-2]=(char)('0'+number);
    ui_text(out,v,f,clockwise,8,label);
}
