# K2 Unlocked base system features

K2 Unlocked uses Alpine Linux 3.25.0 as its base operating system. It provides the networking, tools, libraries, and service management needed by the printer applications, without a desktop environment.

## Package management

Alpine's APK package manager lets you install extra tools and update supported K2 packages. The base system's packages are pinned to tested versions, so routine package updates leave that foundation intact. Base-system upgrades arrive through new firmware images.

## Individual service control

OpenRC manages services separately. You can check or restart a service, such as the camera, without restarting the whole printer. Services retain the startup dependencies they need to operate correctly.

## Remote access and file transfers

Dropbear provides password-authenticated SSH access for administration and troubleshooting. SFTP and modern SCP clients can transfer files over the same connection.

The SFTP helper runs only during file transfers, without a separate background service or listening port.

## Wi-Fi and Ethernet

Wi-Fi authentication, DHCP, DNS tools, and network diagnostics provide the software needed to connect through wireless or wired networks. Connection settings are stored on the printer rather than included in generic downloadable images.

## Time synchronization and time zones

Chrony keeps the system clock synchronized when a time source is available. The included time-zone database supports local time for the interface and timestamps.

## Ready-to-use application dependencies

Python 3.14 and prepared Klipper and Moonraker environments supply the dependencies those applications need. Native libraries and media tools, including FFmpeg, support camera processing and other firmware components.

These dependencies are prepared during the build, avoiding compilation on the printer.

## Web interface hosting

nginx serves the web interfaces and routes requests to printer services. The assembled firmware supplies Fluidd, Mainsail, and their configuration on top of this base.

## Everyday administration tools

Tools such as nano, wget, zip, and unzip make it easier to edit files, download resources, and collect reports. Filesystem, USB, process, and network utilities support troubleshooting directly on the printer.

## Separate application accounts

Klipper, Moonraker, the touchscreen, camera, and Creality Bridge run under separate service accounts. Each receives access to the devices and files it needs, while root remains available for administration.

## Persistent settings and bounded logs

A read-only system base is combined with writable storage for settings and application data. Temporary system logs use a limited RAM workspace with rotation, reducing persistent writes and preventing uncontrolled log growth.

Klipper and Moonraker retain their own logs on persistent storage. RAM-backed system logs are cleared on reboot.
