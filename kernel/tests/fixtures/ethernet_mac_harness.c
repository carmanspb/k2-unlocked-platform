// SPDX-License-Identifier: GPL-3.0-only
// Test harness: placeholders replaced with production helper and selection code.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#define EPROBE_DEFER 517
#define ETH_ALEN 6
#define MD5_DIGEST_SIZE 16
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
typedef uint8_t u8;
struct device { void *of_node; };
struct nvmem_cell { int unused; };
static struct nvmem_cell cell;
static int compatible, named, get_error, read_error, gets, reads, puts;
static const u8 *input;
static size_t input_len;
static void (*digest_fn)(const u8 *, size_t, u8 *);
static int of_device_is_compatible(void *node, const char *name) {
    return compatible && !strcmp(name, "allwinner,sun20i-d1-emac");
}
static int of_property_match_string(void *node, const char *property, const char *name) {
    return named && !strcmp(property, "nvmem-cell-names") &&
           !strcmp(name, "allwinner,sid-chipid") ? 0 : -1;
}
static struct nvmem_cell *nvmem_cell_get(struct device *dev, const char *name) {
    ++gets;
    if (strcmp(name, "allwinner,sid-chipid")) return (void *)-EINVAL;
    return get_error ? (void *)(intptr_t)get_error : &cell;
}
static u8 *nvmem_cell_read(struct nvmem_cell *cell, size_t *len) {
    ++reads;
    if (read_error) return (void *)(intptr_t)read_error;
    u8 *copy = malloc(input_len ? input_len : 1);
    memcpy(copy, input, input_len);
    *len = input_len;
    return copy;
}
static void nvmem_cell_put(struct nvmem_cell *cell) { ++puts; }
static const void *memchr_inv(const void *p, int value, size_t n) {
    const u8 *bytes = p;
    for (size_t i = 0; i < n; ++i) if (bytes[i] != value) return bytes + i;
    return NULL;
}
#define kfree free
#define md5 digest_fn
/* SID_HELPER */
int run(const u8 *sid, size_t len, u8 *addr, int model, int cell_named,
        int gerr, int rerr, void (*hash)(const u8 *, size_t, u8 *)) {
    struct device dev = {0};
    input = sid; input_len = len; compatible = model; named = cell_named;
    get_error = gerr; read_error = rerr; digest_fn = hash;
    gets = reads = puts = 0;
    return sun8i_dwmac_sid_mac(&dev, addr);
}
int accesses(void) { return 100 * gets + 10 * reads + puts; }
struct net_device { u8 dev_addr[6]; };
struct platform { u8 fallback_mac[6]; };
struct stmmac_priv {
    struct net_device *dev;
    struct platform *plat;
    void *hw, *device;
};
static u8 hardware_address[6];
static int random_called, hardware_reads;
static int is_valid_ether_addr(const u8 *addr) {
    return !(addr[0] & 1) && memchr_inv(addr, 0, 6);
}
static void stmmac_get_umac_addr(struct stmmac_priv *priv, void *hw, u8 *addr, int n) {
    ++hardware_reads;
    memcpy(addr, hardware_address, 6);
}
static void eth_hw_addr_set(struct net_device *dev, const u8 *addr) {
    memcpy(dev->dev_addr, addr, 6);
}
static void eth_hw_addr_random(struct net_device *dev) {
    ++random_called;
}
#define dev_info(...)
/* ADDRESS_CHECKER */
int choose(const u8 *firmware, const u8 *hardware, const u8 *fallback, u8 *selected) {
    struct net_device dev;
    struct platform plat;
    struct stmmac_priv priv = {.dev = &dev, .plat = &plat};
    memcpy(dev.dev_addr, firmware, 6);
    memcpy(plat.fallback_mac, fallback, 6);
    memcpy(hardware_address, hardware, 6);
    random_called = hardware_reads = 0;
    stmmac_check_ether_addr(&priv);
    memcpy(selected, dev.dev_addr, 6);
    return 10 * hardware_reads + random_called;
}
