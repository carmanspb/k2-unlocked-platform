// SPDX-License-Identifier: GPL-2.0-only
/* Select the T113 OPP voltage profile using read-only speed/bin cells. */
#include <linux/cpu.h>
#include <linux/init.h>
#include <linux/nvmem-consumer.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_opp.h>
#include <linux/slab.h>
#include "board-math.h"

static int k2_read_bin(struct device_node *node, const char *name, u32 *value)
{
	struct nvmem_cell *cell;
	void *data;
	size_t length;
	int ret;

	cell = of_nvmem_cell_get(node, name);
	if (IS_ERR(cell))
		return PTR_ERR(cell);
	data = nvmem_cell_read(cell, &length);
	nvmem_cell_put(cell);
	if (IS_ERR(data))
		return PTR_ERR(data);
	ret = k2_cell_word(data, length, value);
	kfree(data);
	return ret ? -EINVAL : 0;
}

static int k2_cpufreq_read_profile(struct platform_device *pdev, struct device *cpu,
				  unsigned int *profile)
{
	struct device_node *opp;
	u32 speed, bin;
	int ret;

	opp = dev_pm_opp_of_get_opp_desc_node(cpu);
	if (!opp)
		return -ENOENT;
	if (!of_device_is_compatible(opp, "allwinner,sun8i-t113-operating-points")) {
		of_node_put(opp);
		return -ENODEV;
	}
	ret = k2_read_bin(opp, "speed", &speed);
	if (!ret)
		ret = k2_read_bin(opp, "bin", &bin);
	of_node_put(opp);
	if (ret)
		return dev_err_probe(&pdev->dev, ret, "Cannot read CPU bin cells\n");
	*profile = k2_speed_profile(speed, bin);
	return 0;
}

static int k2_cpufreq_probe(struct platform_device *pdev)
{
	struct device *cpu = get_cpu_device(0);
	struct dev_pm_opp_config config = {};
	struct platform_device *child;
	unsigned int index, profile, mask;
	int *tokens, ret;
	char name[16];

	if (!cpu)
		return -ENODEV;
	ret = k2_cpufreq_read_profile(pdev, cpu, &profile);
	if (ret)
		return ret;
	snprintf(name, sizeof(name), "speed%u", profile);
	mask = BIT(profile);
	config.prop_name = name;
	config.supported_hw = &mask;
	config.supported_hw_count = 1;
	tokens = devm_kcalloc(&pdev->dev, nr_cpu_ids, sizeof(*tokens), GFP_KERNEL);
	if (!tokens)
		return -ENOMEM;
	for (index = 0; index < nr_cpu_ids; index++)
		tokens[index] = -1;
	for_each_present_cpu(index) {
		cpu = get_cpu_device(index);
		if (!cpu) {
			ret = -ENODEV;
			goto unwind;
		}
		ret = dev_pm_opp_set_config(cpu, &config);
		if (ret < 0)
			goto unwind;
		tokens[index] = ret;
	}
	child = platform_device_register_simple("cpufreq-dt", -1, NULL, 0);
	if (IS_ERR(child)) {
		ret = PTR_ERR(child);
		goto unwind;
	}
	return 0;
unwind:
	for_each_present_cpu(index)
		if (tokens[index] >= 0)
			dev_pm_opp_clear_config(tokens[index]);
	return ret;
}

static struct platform_driver k2_cpufreq_driver = {
	.probe = k2_cpufreq_probe,
	.driver = { .name = "k2-cpufreq", .suppress_bind_attrs = true },
};

/* Device creation is separate so read-only NVMEM dependency deferral works. */
static int __init k2_cpufreq_device_init(void)
{
	struct platform_device *pdev;
	int ret;

	if (!of_machine_is_compatible("creality,k2plus") &&
	    !of_machine_is_compatible("creality,k2pro") &&
	    !of_machine_is_compatible("creality,k2"))
		return 0;
	ret = platform_driver_register(&k2_cpufreq_driver);
	if (ret)
		return ret;
	pdev = platform_device_register_simple("k2-cpufreq", -1, NULL, 0);
	if (IS_ERR(pdev)) {
		platform_driver_unregister(&k2_cpufreq_driver);
		return PTR_ERR(pdev);
	}
	return 0;
}
device_initcall(k2_cpufreq_device_init);
