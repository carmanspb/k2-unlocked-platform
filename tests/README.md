# Regression tests

Run from the repository root:

```sh
python3 -m unittest discover -s tests -v
```

The entry point discovers the suites in `kernel/tests/`, `platform/tests/` and
`compatibility-check/tests/`. Use the same
discovery root for focused runs so cross-suite fixtures remain importable:

```sh
python3 -m unittest discover -s tests -p 'test_kernel_test*.py' -v
python3 -m unittest discover -s tests -p 'test_minimal*.py' -v
```

Stock-Python checks use
[`compatibility-check/build/check-stock-python.py`](../compatibility-check/build/check-stock-python.py).
Host tests and VM checks do not establish physical printer compatibility.
