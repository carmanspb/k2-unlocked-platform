"""Convert the bundled still to fixed RGB bytes; no target image decoder needed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ('tools/kernel-test/assets/splash.png',
          'tools/kernel-test/runtime/diagnostic/screen-ui.h',
          'scripts/assemble/screen-assets.py',
          'tools/kernel-test/runtime/diagnostic/screen-font.h',
          'tools/kernel-test/assets/NotoSans-Regular.ttf',
          'tools/kernel-test/assets/Noto-LICENSE',
          'scripts/assemble/screen-font.py',
          'tools/kernel-test/runtime/minimal-linux/screen-status')


def pixels():
    from PIL import Image
    with Image.open(ROOT / INPUTS[0]) as image:
        if image.format != 'PNG' or image.size != (800, 480) or image.mode != 'RGB' or image.info:
            raise ValueError('Expected the metadata-free 800x480 RGB splash still')
        return image.tobytes()


def install(tree, common):
    target = common.safe_target(tree, 'usr/share/k2-unlocked/kernel-test/splash.rgb')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pixels())
    target.chmod(0o644)
    license_file = common.safe_target(tree, 'usr/share/licenses/k2-kernel-test/Noto-LICENSE')
    license_file.parent.mkdir(parents=True, exist_ok=True)
    license_file.write_bytes((ROOT / 'tools/kernel-test/assets/Noto-LICENSE').read_bytes())
    license_file.chmod(0o644)
