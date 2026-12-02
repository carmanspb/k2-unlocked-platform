# Python runtime

Firmware assemblers can use this reference to identify the Platform
environments and their build inputs. The locked ARMv7 Alpine build uses
Python 3.14 and musl. Match the Python ABI and architecture when adding native
extensions.

| Environment | Installed directory |
| --- | --- |
| Klipper | `/usr/lib/k2-unlocked/venvs/klipper/` |
| Moonraker | `/usr/lib/k2-unlocked/venvs/moonraker/` |

Component repositories declare their dependencies. Platform prepares both
environments from reviewed locks and checks their imports before export.
Source wheels build in a disposable target tree.

## Prepare a wheelhouse

1. Build an APK-only target using [the Alpine builder](alpine-base.md).
2. From the repository root, prepare a wheelhouse from the cached build
   packages and Python inputs.

   ```sh
   python3 platform/build/build-component-wheels.py \
     --base-target TARGET_DIR --apk-cache BUILD_APK_CACHE \
     --python-cache PYTHON_INPUT_CACHE --output BUILD_DIR \
     --proot PROOT --qemu QEMU_ARM
   ```

   Replace the uppercase values with local paths. Point `TARGET_DIR` at
   the APK-only build's `target/`. The builder writes the wheelhouse manifest
   in `BUILD_DIR/wheels/`.

3. Supply the wheelhouse to `build-alpine.py --wheelhouse` and confirm that
   its provenance and import checks pass.
