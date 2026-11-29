# Regression tests

Run from the repository root:

```sh
python3 -m unittest discover -s tests -v
```

The suites are grouped under `kernel/`, `rootfs/` and `kernel_test/`. The
`fixtures/` directory contains shared native harness sources. Use the same
discovery root for focused runs so cross-suite fixtures remain importable:

```sh
python3 -m unittest discover -s tests -p 'test_kernel_test*.py' -v
python3 -m unittest discover -s tests -p 'test_minimal*.py' -v
```

Stock-Python checks use
[`tools/kernel-test/host/check-stock-python.py`](../tools/kernel-test/host/check-stock-python.py).
Host tests and VM checks do not establish physical printer compatibility.
