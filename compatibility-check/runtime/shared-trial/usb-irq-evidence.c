// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Read-only EHCI observations for the compatibility trial (not a register readback).
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef K2_EVIDENCE_ROOT
#define K2_EVIDENCE_ROOT ""
#endif
#define DT K2_EVIDENCE_ROOT "/proc/device-tree/soc"
#define PLATFORM K2_EVIDENCE_ROOT "/sys/bus/platform/devices"
#define FALLBACK K2_EVIDENCE_ROOT "/sys/module/ehci_hcd/parameters/log2_irq_thresh"
#define INTERRUPTS K2_EVIDENCE_ROOT "/proc/interrupts"
#define UPTIME K2_EVIDENCE_ROOT "/proc/uptime"
#define PATH_CAP 512
#define MAX_HOSTS 16

struct host { char name[13]; int bus; char exponent[8]; bool camera; };

static bool read_value(const char *path, char *value, size_t cap) {
    FILE *file = fopen(path, "r");
    if (!file) return false;
    bool ok = fgets(value, (int)cap, file) != NULL;
    fclose(file);
    if (ok) value[strcspn(value, "\r\n")] = 0;
    return ok;
}

static bool integer(const char *text, uint64_t *value) {
    if (!*text) return false;
    for (const char *p = text; *p; ++p)
        if (!isdigit((unsigned char)*p)) return false;
    char *end;
    errno = 0;
    unsigned long long number = strtoull(text, &end, 10);
    if (errno || *end) return false;
    *value = number;
    return true;
}

static bool ehci_node(const char *node) {
    char path[PATH_CAP], data[256];
    if (snprintf(path, sizeof(path), "%s/compatible", node) >= (int)sizeof(path)) return false;
    FILE *file = fopen(path, "rb");
    if (!file) return false;
    size_t len = fread(data, 1, sizeof(data), file);
    fclose(file);
    for (size_t pos = 0; pos < len;) {
        size_t n = strnlen(data + pos, len - pos);
        if (n == len - pos) break;
        if (!strcmp(data + pos, "generic-ehci") || (n >= 5 && !strcmp(data + pos + n - 5, "-ehci"))) return true;
        pos += n + 1;
    }
    return false;
}

static int root_bus(const char *host) {
    char directory[PATH_CAP], path[PATH_CAP], value[32];
    if (snprintf(directory, sizeof(directory), "%s/%s", PLATFORM, host) >= (int)sizeof(directory)) return -1;
    DIR *dir = opendir(directory);
    if (!dir) return -1;
    int bus = -1;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (strncmp(entry->d_name, "usb", 3)) continue;
        uint64_t index, number;
        if (!integer(entry->d_name + 3, &index) || index > 999 || !index) continue;
        if (snprintf(path, sizeof(path), "%s/%s/busnum", directory, entry->d_name) >= (int)sizeof(path)) continue;
        if (!read_value(path, value, sizeof(value)) || !integer(value, &number) || number != index) continue;
        if (bus >= 0) { bus = -2; break; }
        bus = (int)number;
    }
    closedir(dir);
    return bus;
}

static size_t hosts(struct host *items) {
    DIR *dir = opendir(DT);
    if (!dir) return 0;
    size_t count = 0;
    struct dirent *entry;
    while (count < MAX_HOSTS && (entry = readdir(dir))) {
        if (strncmp(entry->d_name, "usb@", 4)) continue;
        const char *address = entry->d_name + 4;
        size_t length = strlen(address);
        if (length < 6 || length > 8 || strspn(address, "0123456789abcdef") != length) continue;
        char node[PATH_CAP], path[PATH_CAP];
        if (snprintf(node, sizeof(node), "%s/%s", DT, entry->d_name) >= (int)sizeof(node) || !ehci_node(node)) continue;
        struct host *item = &items[count++];
        snprintf(item->name, sizeof(item->name), "%s.usb", address);
        item->bus = root_bus(item->name);
        if (snprintf(path, sizeof(path), "%s/k2,chamber-camera", node) >= (int)sizeof(path)) continue;
        item->camera = access(path, F_OK) == 0;
        strcpy(item->exponent, "absent");
        if (snprintf(path, sizeof(path), "%s/k2,log2-irq-threshold", node) >= (int)sizeof(path)) continue;
        if (access(path, F_OK) != 0) continue;
        strcpy(item->exponent, "invalid");
        FILE *file = fopen(path, "rb");
        if (!file) continue;
        uint8_t bytes[5];
        size_t len = fread(bytes, 1, sizeof(bytes), file);
        fclose(file);
        if (len == 4 && bytes[0] == 0 && bytes[1] == 0 && bytes[2] == 0 && bytes[3] <= 6) {
            item->exponent[0] = '0' + bytes[3];
            item->exponent[1] = 0;
        }
    }
    closedir(dir);
    return count;
}

static bool irq_counter(int bus, uint64_t *irq, uint64_t *total) {
    FILE *file = fopen(INTERRUPTS, "r");
    if (!file) return false;
    char line[4096], label[32];
    snprintf(label, sizeof(label), "ehci_hcd:usb%d", bus);
    unsigned cpus = 0, matches = 0;
    if (fgets(line, sizeof(line), file)) {
        char *save, *token = strtok_r(line, " \t\r\n", &save);
        while (token && !strncmp(token, "CPU", 3)) { cpus++; token = strtok_r(NULL, " \t\r\n", &save); }
    }
    while (cpus && fgets(line, sizeof(line), file)) {
        if (!strchr(line, '\n') || strchr(line, ',')) continue; // shared IRQ not attributable
        char *save, *token = strtok_r(line, " \t\r\n", &save);
        if (!token) continue;
        size_t length = strlen(token);
        if (!length || token[length - 1] != ':') continue;
        token[length - 1] = 0;
        uint64_t number, sum = 0, count;
        if (!integer(token, &number)) continue;
        unsigned i;
        for (i = 0; i < cpus; ++i) {
            token = strtok_r(NULL, " \t\r\n", &save);
            if (!token || !integer(token, &count) || UINT64_MAX - sum < count) break;
            sum += count;
        }
        if (i != cpus) continue;
        char *last = NULL;
        while ((token = strtok_r(NULL, " \t\r\n", &save))) last = token;
        if (last && !strcmp(last, label)) { matches++; *irq = number; *total = sum; }
    }
    fclose(file);
    return matches == 1;
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    struct host items[MAX_HOSTS] = {0};
    size_t count = hosts(items);
    if (!strcmp(argv[1], "config")) {
        char value[32];
        printf("usb-irq-evidence=observed\n");
        printf("usb-irq-fallback=%s\n", read_value(FALLBACK, value, sizeof(value)) && strlen(value) == 1 && value[0] >= '0' && value[0] <= '6' ? value : "unknown");
        for (size_t i = 0; i < count; ++i) {
            struct host *item = &items[i];
            char bus[16];
            if (item->bus >= 0) snprintf(bus, sizeof(bus), "%d", item->bus);
            else strcpy(bus, item->bus == -2 ? "ambiguous" : "unknown");
            printf("usb-irq-config host=%s marker=%s dt=%s bus=%s\n", item->name, item->camera ? "present" : "absent", item->exponent, bus);
        }
        return 0;
    }
    if (strcmp(argv[1], "begin") && strcmp(argv[1], "end")) return 2;
    char value[64];
    if (!read_value(UPTIME, value, sizeof(value))) return 0;
    value[strcspn(value, " \t")] = 0;
    if (strspn(value, "0123456789.") != strlen(value)) return 0;
    for (size_t i = 0; i < count; ++i) {
        uint64_t irq = 0, total = 0;
        if (items[i].bus >= 0 && irq_counter(items[i].bus, &irq, &total))
            printf("usb-irq-sample stage=%s host=%s bus=%d irq=%" PRIu64 " uptime=%s total=%" PRIu64 "\n",
                   argv[1], items[i].name, items[i].bus, irq, value, total);
    }
    return 0;
}
