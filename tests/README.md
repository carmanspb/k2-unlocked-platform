# Run the host tests

Use this guide to run the kernel, compatibility, and Platform regression
suites on your development host. Install the host dependencies listed in the
[verification workflow](../.github/workflows/verify.yml).

From the repository root, run the full suite.

```sh
python3 -m unittest discover -s tests -v
```

| Suite | What it exercises |
| --- | --- |
| [Kernel](../kernel/tests/) | Build inputs and configuration, image and module handling, and board support. The compiled ARM board selector has a [separate audit](../docs/development/kernel-build.md#verify-the-build). |
| [Compatibility check](../compatibility-check/tests/) | Installer and bundle validation, staging and readback, simulated one-time requests, reporting, and restoration. |
| [Platform](../platform/tests/) | Base archive and runtime dependency checks, provisioning and OpenRC ordering, network and SSH helpers, update preparation, slot selection, and boot confirmation. |

For a focused run, use the same entry point so tests can share fixtures.

```sh
python3 -m unittest discover -s tests -p 'test_kernel_test*.py' -v
```

Check the reported test count, failures, and skips. Record host results
separately from any [hardware validation](../docs/development/kernel-validation.md).
