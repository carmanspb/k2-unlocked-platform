"""Match SDIO identities observed in ARM guests to the packaged kernel modules."""
import fnmatch
import json
from pathlib import Path
import re
import sys
import tarfile

EXPECTED = {
    'ap6256-cis': {'brcmfmac'},
    'ap6212a-cis': {'brcmfmac'},
    'aic8800dc': {'aic8800_bsp', 'aic8800_fdrv'},
    'aic8800d80-cis': {'aic8800_bsp', 'aic8800_fdrv'},
}


def driver_matches(archive, observations):
    with tarfile.open(archive) as bundle:
        indexes = [m for m in bundle if m.isfile() and m.name.endswith('/modules.alias')]
        if len(indexes) != 1:
            raise ValueError('expected one modules.alias in the kernel module archive')
        index = indexes[0]
        aliases = [line.split()[1:] for line in bundle.extractfile(index).read().decode().splitlines()
                   if line.startswith('alias sdio:')]
        prefix = index.name.removesuffix('modules.alias')
        files = {Path(m.name).stem for m in bundle if m.isfile() and m.name.startswith(prefix)
                 and m.name.endswith('.ko') and m.size}
    results = {}
    for radio, drivers in EXPECTED.items():
        ids = observations.get(radio, set())
        if len(ids) != 1:
            raise ValueError(f'{radio} expected a single SDIO identity, got {ids}')
        alias = next(iter(ids))
        matched = {name for pattern, name in aliases if fnmatch.fnmatchcase(alias, pattern)}
        missing = drivers - (matched & files)
        if missing:
            raise ValueError(f'{radio} {alias} missing matching modules {sorted(missing)}')
        results[radio] = (alias, sorted(drivers))
    return results


def main(archive, logs):
    observations = {}
    for case in json.loads((logs / 'hardware.json').read_text())['cases']:
        serial = (logs / case['log']).read_text()
        observed = re.findall(r'^K2SYS /sys/bus/sdio/devices/[^/]+:1/modalias (sdio:\S+)', serial, re.M)
        observations.setdefault(case['radio'], set()).update(observed)
    drivers = driver_matches(archive, observations)
    with (logs / 'hardware.md').open('a') as output:
        print('\n### Packaged Wi-Fi modules\n', file=output)
        for radio, (alias, names) in drivers.items():
            print(f"- {radio} — `{alias}` matched {', '.join(names)}", file=output)
        print('\nThis checks module files and aliases. Wi-Fi association requires a printer.', file=output)


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
