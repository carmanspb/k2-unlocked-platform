/* SPDX-License-Identifier: GPL-2.0 */
/* Included by the ARM decompressor's atags_to_fdt.c. */

static bool k2_has_argument(const char *args, int len, const char *token)
{
	int i = 0, size = strlen(token);

	if (!args || len <= 0 || args[len - 1])
		return false;

	while (i < len && args[i]) {
		int start = i;

		while (i < len && args[i] && args[i] != ' ')
			++i;
		if (i - start == size && !memcmp(args + start, token, size))
			return true;
		while (i < len && args[i] == ' ')
			++i;
	}
	return false;
}

static int k2_copy_chosen(const void *incoming, int chosen, void *selected,
			  const char *name)
{
	int len;
	const void *value = fdt_getprop(incoming, chosen, name, &len);

	return value ? setprop(selected, "/chosen", name, (void *)value, len) : 0;
}

/* Keep firmware-owned RAM unavailable to Linux after replacing the FDT. */
static int k2_has_reservation(const void *tree, uint64_t address, uint64_t size)
{
	uint64_t found_address, found_size;
	int count = fdt_num_mem_rsv(tree), i;

	if (count < 0)
		return count;
	for (i = 0; i < count; ++i) {
		if (fdt_get_mem_rsv(tree, i, &found_address, &found_size))
			return -FDT_ERR_BADLAYOUT;
		if (found_address == address && found_size == size)
			return 1;
	}
	return 0;
}

static int k2_copy_reservations(const void *incoming, void *selected)
{
	uint64_t address, size;
	int count = fdt_num_mem_rsv(incoming), i, present, error;

	if (count < 0)
		return count;
	for (i = 0; i < count; ++i) {
		if (fdt_get_mem_rsv(incoming, i, &address, &size) ||
		    address + size < address)
			return -FDT_ERR_BADVALUE;
		present = k2_has_reservation(selected, address, size);
		if (present < 0)
			return present;
		if (!present) {
			error = fdt_add_mem_rsv(selected, address, size);
			if (error)
				return error;
		}
	}
	return 0;
}

static void k2_select_device_tree(const void *incoming, void *appended,
				 int workspace)
{
	const char *compatible = NULL, *name = NULL, *args;
	void *selected = appended;
	int len, args_len = 0, chosen, size, capacity = workspace;

	/* Leave single-board diagnostic builds untouched. */
	if (!incoming || incoming == appended || fdt_check_header(incoming) ||
	    !fdt_getprop(appended, 0, "creality,k2pro-dtb", &len) ||
	    len < sizeof(struct fdt_header))
		return;

	args = getprop(incoming, "/chosen", "bootargs", &args_len);
	/* The DSI panels are shared. Only an explicit model can identify F021. */
	if (!fdt_node_check_compatible(incoming, 0, "creality,k2") ||
	    k2_has_argument(args, args_len, "k2_compat_model=k2")) {
		compatible = "creality,k2";
		name = "creality,k2-dtb";
	} else if (!fdt_node_check_compatible(incoming, 0, "creality,k2pro") ||
		   k2_has_argument(args, args_len, "lcm_id=st7701_9bit_mipi_tjc_480_800") ||
		   k2_has_argument(args, args_len, "lcm_id=nv3049_mipi_tjc39_480_800")) {
		compatible = "creality,k2pro";
		name = "creality,k2pro-dtb";
	}

	if (compatible) {
		const void *embedded = fdt_getprop(appended, 0, name, &len);

		if (!embedded || len < sizeof(struct fdt_header))
			return;
		/* FDT property data is only four-byte aligned. Validate an aligned copy. */
		size = (fdt_totalsize(appended) + 7) & ~7;
		capacity = workspace - size;
		if (capacity < len)
			return;
		selected = (char *)appended + size;
		memcpy(selected, embedded, len);
		if (fdt_check_header(selected) || fdt_totalsize(selected) != len ||
		    fdt_node_check_compatible(selected, 0, compatible))
			return;
	}

	if (fdt_open_into(selected, selected, capacity))
		return;
	if (!compatible) {
		fdt_delprop(selected, 0, "creality,k2pro-dtb");
		fdt_delprop(selected, 0, "creality,k2-dtb");
	}

	if (k2_copy_reservations(incoming, selected))
		return;

	chosen = fdt_path_offset(incoming, "/chosen");
	if (chosen >= 0 &&
	    (k2_copy_chosen(incoming, chosen, selected, "bootargs") ||
	     k2_copy_chosen(incoming, chosen, selected, "linux,initrd-start") ||
	     k2_copy_chosen(incoming, chosen, selected, "linux,initrd-end")))
		return;

	if (fdt_pack(selected))
		return;
	if (compatible)
		fdt_move(selected, appended, workspace);
}
