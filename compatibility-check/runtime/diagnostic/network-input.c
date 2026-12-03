// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform-research
// Fixed USB credential envelope. No shell commands, serial console or disk writes.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <termios.h>
#include <time.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int hex(const char *s,size_t n) {
    for(size_t i=0;i<n;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return 0;
    return 1;
}
static int envelope(char *line,char **ssid,char **psk) {
    if(strncmp(line,"K2WIFI1 ",8))return -1;
    char *space=strchr(line+8,' ');if(!space)return -1;
    *space=0;*ssid=line+8;*psk=space+1;
    size_t n=strlen(*ssid);
    return n>=2&&n<=64&&!(n%2)&&hex(*ssid,n)&&strlen(*psk)==64&&hex(*psk,64)?0:-1;
}
static int write_config(char *line,const char *path) {
    char *ssid,*psk;
    if(envelope(line,&ssid,&psk))return -1;
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if(fd<0)return -1;
    int okay=dprintf(fd,"ctrl_interface=/run/private/wpa\nupdate_config=0\nnetwork={\nssid=%s\npsk=%s\nkey_mgmt=WPA-PSK\nproto=RSN\n}\n",ssid,psk)>0;
    if(close(fd))okay=0;
    return okay?0:-1;
}
static int status(void) {
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC,0);if(fd<0)return 1;
    struct sockaddr_un local={.sun_family=AF_UNIX},remote={.sun_family=AF_UNIX};
    strcpy(local.sun_path,"/run/private/wpa-client");strcpy(remote.sun_path,"/run/private/wpa/wlan0");
    int result=1;
    if(bind(fd,(struct sockaddr*)&local,sizeof(local))) {close(fd);return 1;}
    if(!connect(fd,(struct sockaddr*)&remote,sizeof(remote))&&send(fd,"STATUS",6,0)==6) {
        struct pollfd p={.fd=fd,.events=POLLIN};
        if(poll(&p,1,500)>0) {
            char response[8192]={0};ssize_t n=recv(fd,response,sizeof(response)-1,0);
            if(n>0 && n<(ssize_t)sizeof(response)-1 &&
                (!strncmp(response,"wpa_state=COMPLETED\n",20)||strstr(response,"\nwpa_state=COMPLETED\n")))result=0;
            explicit_bzero(response,sizeof(response));
        }
    }
    close(fd);unlink(local.sun_path);return result;
}
int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--status"))return status();
    if(argc!=1)return 2;
    umask(077);
    unsigned major_id,minor_id;char extra;
    FILE *sys=fopen("/sys/class/tty/ttyGS0/dev","r");if(!sys)return 1;
    int matched=fscanf(sys,"%u:%u%c",&major_id,&minor_id,&extra);fclose(sys);
    if(matched!=3||extra!='\n')return 1;
    struct stat st;dev_t expected=makedev(major_id,minor_id);
    if(lstat("/dev/ttyGS0",&st)||!S_ISCHR(st.st_mode)||st.st_rdev!=expected)return 1;
    int fd=open("/dev/ttyGS0",O_RDONLY|O_NOCTTY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if(fd<0)return 1;
    if(fstat(fd,&st)||!S_ISCHR(st.st_mode)||st.st_rdev!=expected){close(fd);return 1;}
    struct termios settings;
    if(tcgetattr(fd,&settings)){close(fd);return 1;}
    cfmakeraw(&settings);if(tcsetattr(fd,TCSANOW,&settings)){close(fd);return 1;}
    char line[160]={0};size_t used=0;int overflow=0,result=1;
    time_t start=time(NULL);
    puts("network-USB-settings-ready");fflush(stdout);
    while(time(NULL)-start<60) {
        struct pollfd p={.fd=fd,.events=POLLIN};if(poll(&p,1,250)<=0)continue;
        char byte;ssize_t n=read(fd,&byte,1);if(n!=1)continue;
        if(byte=='\n') {
            if(!overflow&&used&&line[used-1]!='\r'&&!write_config(line,"/run/private/wpa.conf")) {result=0;break;}
            /* Invalid input must never reach logs, and is not retried. */
            break;
        }
        if(used+1<sizeof(line)){line[used++]=byte;line[used]=0;}else overflow=1;
    }
    explicit_bzero(line,sizeof(line));close(fd);
    puts(result?"network-USB-settings-unavailable":"network-USB-settings-received-in-RAM");
    return result;
}
