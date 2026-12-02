# Base Linux system

Use this reference to decide what belongs in a Platform build and what
firmware assembly supplies.

Platform builds Alpine ARMv7 with apk, OpenRC, networking, timekeeping,
logging, Dropbear, device support, and administrative tools. Platform also
prepares the Python dependencies declared by the component repositories.
See the [dependency environments](python-runtime.md).

The main K2 Unlocked project selects application releases and assembles the
firmware with their application artifacts and configuration. Platform supplies
the base services and the accounts those applications use. See
[service accounts and SSH](platform-services.md).

Build the base with the [Alpine build guide](alpine-base.md). The archive
is an input to firmware assembly. Confirm runtime behavior independently
from kernel and hardware validation.
