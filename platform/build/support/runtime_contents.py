"""Runtime export policy shared by image assembly and artifact validation."""
from pathlib import PurePosixPath
import tarfile

BUILD_SUFFIXES = {'.h', '.hpp', '.pxd', '.pyi', '.a', '.o', '.obj', '.asm'}
VENV_BUILD_SUFFIXES = {'.c', '.cpp', '.pyc'}
TEST_DIRECTORIES = {'test', 'tests', 'benchmarks'}
VENV_PREFIX = ('usr', 'lib', 'k2-unlocked', 'venvs')


def runtime_content_reason(name):
    path = PurePosixPath(name)
    parts = path.parts
    if path.is_absolute() or '..' in parts:
        raise ValueError('Unsafe runtime archive path: ' + name)
    if parts[:2] not in (('usr', 'include'), ('usr', 'lib')):
        return None
    if path.suffix in BUILD_SUFFIXES:
        return 'development header or compilation input'
    if parts[:3] == ('usr', 'lib', 'debug'):
        return 'debug symbols'
    if 'site-packages' in parts:
        package_parts = parts[parts.index('site-packages') + 1:]
        if any(part in TEST_DIRECTORIES for part in package_parts):
            return 'dependency tests or benchmarks'
    if len(parts) > 3 and parts[2].startswith('python3.') and parts[3] == 'test':
        return 'Python standard-library tests'
    if parts[:4] == VENV_PREFIX and (path.suffix in VENV_BUILD_SUFFIXES or path.name == 'cffi-gen-src'):
        return 'virtual-environment build artifact'
    return None


def unwanted_runtime_files(target):
    return sorted(path.relative_to(target).as_posix() for path in target.rglob('*')
                  if runtime_content_reason(path.relative_to(target).as_posix()))


def validate_runtime_archive(path):
    with tarfile.open(path, 'r:*') as archive:
        for member in archive:
            reason = runtime_content_reason(member.name)
            if member.islnk():
                reason = reason or runtime_content_reason(member.linkname)
            if reason:
                raise ValueError(f'Non-runtime content in {path.name}: {member.name} ({reason})')
