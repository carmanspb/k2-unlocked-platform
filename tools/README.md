# Platform tools

[`kernel-test/`](kernel-test/) owns the kernel compatibility workflow:

- `host/`: diagnostic preparation, offline audits, VM checks and bundle creation.
- `installer/`: the stock-compatible release installer.
- `runtime/`: the printer command, safety/recovery modules and diagnostic payloads.

Platform builders live under [`scripts/`](../scripts/). The downloaded release
bundle keeps its `./kernel-test` command and flat layout independent of this
source organization. See the [workflow guide](kernel-test/README.md).
