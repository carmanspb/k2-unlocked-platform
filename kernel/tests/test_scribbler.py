"""Verify synthetic USB capture verdicts independently from the emulator."""
import importlib.util
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.git_fixture import isolated_git_environment

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/scribbler/matrix.py'
SPEC = importlib.util.spec_from_file_location('scribbler_matrix', SCRIPT)
matrix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(matrix)

THRESHOLDS = """ehci-platform 4101000.usb: IRQ threshold 64 microframes (8000 us)
ehci-platform 4200000.usb: IRQ threshold 1 microframes (125 us)
"""

CHAMBER = THRESHOLDS + """ehci-platform 4101000.usb: new USB bus registered, assigned bus number 3
uvcvideo 3-1:1.0: Found UVC 1.10
H264 1920x1080 1/15
usb 3-1: K2 chamber bulk capture: IRQ every 5 buffers, 8 ms scan
PROBE frames=60 clean=60 errors=0 startup_errors=0 sequence_gaps=0
"""
SECONDARY = THRESHOLDS + """ehci-platform 4200000.usb: new USB bus registered, assigned bus number 1
uvcvideo 1-1:1.0: Found UVC 1.10
H264 1280x720 1/15
PROBE frames=60 clean=60 errors=0 startup_errors=0 sequence_gaps=0
"""


class ScribblerTests(unittest.TestCase):
    def test_merge_checks_image_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for host in ('boot', *matrix.HOSTS):
                modes = ('plain', *matrix.MODES) if host == 'boot' else matrix.MODES
                rows = [dict(model=model, panel=model, host=host, mode=mode, status='PASS')
                        for model in ('Plus', 'Pro') for mode in modes]
                if host != 'boot':
                    rows.extend(dict(model='K2', panel='Pro', host=host, mode=mode, status='PASS')
                                for mode in modes)
                path = root / f'results-{host}.json'
                path.write_text(json.dumps(dict(sha256='a', cases=rows)))
            matrix.merge(root)
            self.assertEqual(len(json.loads((root / 'results.json').read_text())['cases']), 18)
            for digest, cases in [('b', rows), ('a', rows[:-1]), ('a', rows + rows)]:
                path.write_text(json.dumps(dict(sha256=digest, cases=cases)))
                with self.assertRaises(ValueError):
                    matrix.merge(root)

    PRO = ("panel",)

    def test_periodic_usb_uses_instruction_clock(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp, patch.object(matrix, 'WORK', Path(tmp)):
            (Path(tmp) / 'capture.cpio').touch()
            with patch.object(matrix.subprocess, 'run'):
                for mode in ('iso', 'bulk'):
                    cmd = matrix.stream_command(Path(tmp), 'panel', False, mode, 0, lambda _: b'')
                    self.assertEqual('-icount' in cmd, mode == 'iso')
                    self.assertEqual('shift=3,sleep=off' in cmd, mode == 'iso')

    def test_base_identification_requires_exact_model_and_panel(self):
        log = """Machine model: Creality K2
k2-panel-enabled=panel
fb0: sun4i-drmdrmfb
input: Goodix Capacitive TouchScreen
4101000.usb: EHCI Host Controller
4200000.usb: EHCI Host Controller
"""
        self.assertEqual(matrix.base_boot_errors(log, 'panel'), [])
        self.assertIn('panel enable', matrix.base_boot_errors(log, 'other'))
        for suffix in (' Pro', ' Plus'):
            self.assertIn('wrong base K2 device tree', matrix.base_boot_errors(
                log.replace('Creality K2', 'Creality K2' + suffix), 'panel'))

    def test_batching_follows_controller_not_bus_number(self):
        self.assertEqual(matrix.stream_errors(CHAMBER, 'chamber', 'bulk', False), [])
        self.assertEqual(matrix.stream_errors(SECONDARY, 'secondary', 'iso', True), [])
        self.assertIn('wrong UVC controller', matrix.stream_errors(
            CHAMBER.replace('3-1:', '1-1:'), 'chamber', 'bulk', False))
        self.assertIn('missing chamber batching', matrix.stream_errors(
            CHAMBER, 'chamber', 'iso', False))
        self.assertIn('batching on secondary controller', matrix.stream_errors(
            SECONDARY + 'K2 chamber capture: 64 packets per URB', 'secondary', 'iso', True))

    def test_real_boot_must_keep_regular_usb_at_low_latency(self):
        for log, address in ((CHAMBER.replace("64 microframes (8000 us)", "1 microframes (125 us)"), "4101000"),
                             (CHAMBER.replace("1 microframes (125 us)", "64 microframes (8000 us)"), "4200000")):
            with self.subTest(address=address):
                self.assertIn(f"wrong IRQ threshold at {address}", matrix.stream_errors(log, "chamber", "bulk", False))

    def test_missing_evidence_and_kernel_faults_fail(self):
        for log in (CHAMBER.replace('60', '59'), CHAMBER.replace('H264', 'MJPEG'),
                    CHAMBER.replace('1920', '1280'), CHAMBER + 'Kernel panic'):
            with self.subTest(log=log):
                self.assertTrue(matrix.stream_errors(log, 'chamber', 'bulk', False))

    def test_startup_flag_requires_full_clean_window_and_no_later_errors(self):
        log = SECONDARY.replace('PROBE frames=60', 'flag frame=0 sequence=0 bytes=4 flags=12041\nPROBE frames=61').replace(
            'startup_errors=0', 'startup_errors=1')
        self.assertEqual(matrix.stream_errors(log, 'secondary', 'iso', True), [matrix.STARTUP])
        for bad in (log.replace('frame=0', 'frame=1'), log.replace('sequence=0', 'sequence=1'),
                    log.replace('bytes=4', 'bytes=0'), log.replace('flags=12041', 'flags=12001'),
                    log.replace('clean=60', 'clean=59'), log.replace('frames=61', 'frames=60'),
                    log.replace('errors=0 startup', 'errors=1 startup'),
                    log.replace('sequence_gaps=0', 'sequence_gaps=1'),
                    log.replace('startup_errors=1', 'startup_errors=2'),
                    log + 'flag frame=4 sequence=4 bytes=4 flags=12041\n',
                    log + 'gap frame=5 expected=5 actual=6\n'):
            with self.subTest(log=bad):
                self.assertIn('incomplete or corrupt capture',
                              matrix.stream_errors(bad, 'secondary', 'iso', True))
        for extra in ('PROBE frames=60 clean=60 errors=0 startup_errors=0 sequence_gaps=0\n',
                      'PROBE frames=malformed\n'):
            self.assertIn('missing or duplicate capture receipt',
                          matrix.stream_errors(log + extra, 'secondary', 'iso', True))

    def test_startup_warning_is_visible_without_reopening_stream(self):
        with patch.object(matrix, 'trial', return_value=[matrix.STARTUP]) as trial:
            row = matrix.run_case(self, 'panel', 'iso', 'secondary')
            self.assertEqual(row['status'], 'WARN')
            self.assertTrue(row['startup_warning'])
            trial.assert_called_once()
            self.assertIn('WARN Pro panel', matrix.report([row], 'abc'))

    def test_isolation_failure_remains_failure_even_with_startup_warning(self):
        with patch.object(matrix, 'trial', return_value=[matrix.STARTUP, 'wrong UVC controller']) as trial:
            row = matrix.run_case(self, 'panel', 'iso', 'secondary')
            self.assertEqual(row['status'], 'FAIL')
            self.assertTrue(row['startup_warning'])
            trial.assert_called_once()


class ScribblerTriggers(unittest.TestCase):
    def test_automatic_runs_follow_kernel_inputs(self):
        import fnmatch
        import re
        import runpy
        import sys

        root = SCRIPT.parents[3]
        workflow = (root / '.github/workflows/kernel-audit.yml').read_text()
        self.assertIn('workflow_dispatch:', workflow)
        self.assertIn('workflow_call:', workflow)
        self.assertNotIn('pull_request:', workflow)
        verification = (root / '.github/workflows/verify.yml').read_text()
        self.assertIn('uses: ./.github/workflows/kernel-audit.yml', verification)
        self.assertIn('needs: [host, kernel-inputs, kernel-audit]', verification)
        patterns = re.findall(r"^      - '([^']+)'$", workflow.split('permissions:')[0], re.M)

        def matches(path):
            selected = False
            for pattern in patterns:
                if fnmatch.fnmatchcase(path, pattern.lstrip('!')):
                    selected = not pattern.startswith('!')
            return selected

        with patch.object(sys, 'path', list(sys.path)):
            sources = runpy.run_path(str(root / 'platform/build/build-artifacts.py'))['SOURCES']['kernel']
        for source in sources:
            self.assertTrue(matches(source if source.endswith(('.py', '.sh')) else source + '/input'), source)
        for path in ('kernel/dts/board.dts', 'shared/device_tree.py', 'kernel/tests/audit-shared-boot.py',
                     '.github/scripts/scribbler/capture.c', 'platform/build/host-tools.sh',
                     'kernel/tests/test_scribbler.py', '.github/workflows/verify.yml',
                     '.github/workflows/kernel-audit.yml'):
            self.assertTrue(matches(path), path)
        for path in ('compatibility-check/installer/install.py', 'compatibility-check/runtime/kernel_test.py',
                     'compatibility-check/tests/test_kernel_test_setup.py', 'platform/slot-trial/k2-install.py',
                     'shared/baseline.py', 'shared/sync_inventory.py',
                     'kernel/drivers/README.md', '.github/actions/platform-tests/action.yml'):
            self.assertFalse(matches(path), path)


    def test_required_gate_selects_paths_and_fails_closed(self):
        import runpy
        import subprocess
        import sys
        script = SCRIPT.with_name('inputs.py')
        policy = runpy.run_path(str(script))
        patterns = policy['patterns']()
        for path in ('kernel/dts/k2-pro.dts', 'kernel/drivers/k2-panel.c',
                     '.github/scripts/scribbler/inputs.py', '.github/workflows/verify.yml',
                     '.github/workflows/kernel-audit.yml', 'kernel/tests/test_scribbler.py'):
            self.assertTrue(policy['required']([path], patterns), path)
        for path in ('docs/development/kernel-validation.md', 'kernel/drivers/README.md',
                     'compatibility-check/installer/install.py'):
            self.assertFalse(policy['required']([path], patterns), path)
        for host, inputs, required, audit, valid in (
            ('success', 'success', 'true', 'success', True),
            ('success', 'success', 'false', 'skipped', True),
            ('success', 'success', 'true', 'failure', False),
            ('success', 'success', 'true', 'skipped', False),
            ('success', 'success', 'false', 'failure', False),
            ('success', 'failure', '', 'skipped', False),
            ('failure', 'success', 'true', 'success', False),
            ('success', 'success', '', 'skipped', False),
        ):
            with self.subTest(host=host, inputs=inputs, required=required, audit=audit):
                result = subprocess.run([sys.executable, str(script), 'gate',
                    '--host', host, '--inputs', inputs, '--required', required,
                    '--audit', audit], stdout=subprocess.PIPE)
                self.assertEqual(result.returncode == 0, valid)


    @isolated_git_environment()
    def test_actual_git_diff_handles_renamed_kernel_inputs(self):
        import runpy
        import subprocess
        from types import SimpleNamespace
        choose = runpy.run_path(str(SCRIPT.with_name('inputs.py')))['changed']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root).decode().strip()
            git('init', '-q')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            (root / 'kernel/drivers').mkdir(parents=True)
            (root / 'docs').mkdir()
            (root / 'kernel/drivers/file.c').write_text('kernel')
            (root / 'docs/guide.md').write_text('docs')
            git('add', '.')
            git('commit', '-qm', 'base')
            base = git('rev-parse', 'HEAD')
            (root / 'docs/guide.md').write_text('updated')
            git('commit', '-qam', 'docs')
            docs = git('rev-parse', 'HEAD')
            git('mv', 'kernel/drivers/file.c', 'docs/file.md')
            git('commit', '-qm', 'rename kernel to docs')
            moved = git('rev-parse', 'HEAD')
            with patch.dict(choose.__globals__, {'ROOT': root}):
                self.assertFalse(choose(SimpleNamespace(event='pull_request', base=base, head=docs)))
                self.assertTrue(choose(SimpleNamespace(event='pull_request', base=docs, head=moved)))
                self.assertTrue(choose(SimpleNamespace(event='workflow_dispatch', base='', head='')))
                with self.assertRaises(ValueError):
                    choose(SimpleNamespace(event='pull_request', base='', head=moved))


class RadioPackages(unittest.TestCase):
    @staticmethod
    def archive(path, files, skip):
        import io
        import tarfile

        with tarfile.open(path, 'w') as bundle:
            for name, data in files.items():
                if name == skip:
                    continue
                item = tarfile.TarInfo('lib/modules/test/' + name)
                item.size = len(data)
                bundle.addfile(item, io.BytesIO(data))

    def test_missing_module_and_wrong_alias_fail_even_when_card_enumerates(self):
        import tempfile

        spec = importlib.util.spec_from_file_location('radios', SCRIPT.with_name('radios.py'))
        radios = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(radios)
        observations = {'ap6256-cis': {'sdio:c00v02D0dA9BF'}, 'ap6212a-cis': {'sdio:c00v02D0dA9A6'},
                        'aic8800dc': {'sdio:c07vC8A1dC08D'}, 'aic8800d80-cis': {'sdio:c07vC8A1d0082'}}
        files = {'brcmfmac.ko': b'x', 'aic8800_bsp.ko': b'x', 'aic8800_fdrv.ko': b'x',
                 'modules.alias': b'alias sdio:c*v02D0d* brcmfmac\nalias sdio:c07vC8A1d* aic8800_bsp\n'
                                  b'alias sdio:c*vC8A1d* aic8800_fdrv\n'}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'modules.tar'
            for skip in ('', 'brcmfmac.ko', 'aic8800_bsp.ko', 'aic8800_fdrv.ko', 'modules.alias'):
                self.archive(path, files, skip)
                if skip:
                    with self.assertRaises(ValueError):
                        radios.driver_matches(path, observations)
                else:
                    self.assertEqual(len(radios.driver_matches(path, observations)), 4)
                    with self.assertRaises(ValueError):
                        radios.driver_matches(path, {**observations, 'ap6212a-cis': {'sdio:c00vFFFEd0001'}})


class CombinedReport(unittest.TestCase):
    @staticmethod
    def panel_fixture(root, folder, model):
        (root / folder).mkdir()
        (root / folder / 'scribbler-revision.txt').write_text('a' * 40 + '\n')
        panel_path = root / folder / 'result.json'
        targets = [dict(xy=xy, visible=True, goodix_event=True, panel_state='ready',
                        pixel=[0, 255, 0], outside=[0, 0, 0])
                   for xy in [[60, 60], [419, 60], [240, 400], [60, 739], [419, 739]]]
        panel = dict(image_sha256='a' * 64, targets=targets, visible_targets=5,
                     goodix_events=5, panel_states=['ready'],
                     boot_model=[model], panel_driver_enabled=True,
                     kernel_errors=[])
        panel_path.write_text(json.dumps(panel))
        return panel_path, panel, targets

    def assert_plus_mismatches(self, combine, root, plus_path, plus):
        revision = plus_path.parent / 'scribbler-revision.txt'
        revision.write_text('b' * 40 + '\n')
        text, passed = combine(root, 'test', 'success')
        self.assertFalse(passed)
        self.assertIn('different Scribbler revisions', text)
        revision.write_text('a' * 40 + '\n')
        for changed in (dict(visible_targets=4),dict(image_sha256='b' * 64),dict(boot_model=['Creality K2 Pro'])):
            plus_path.write_text(json.dumps({**plus,**changed}))
            text, passed = combine(root, 'test', 'success')
            self.assertFalse(passed)
        plus_path.unlink()
        text, passed = combine(root, 'test', 'success')
        self.assertFalse(passed)
        self.assertIn('Missing, invalid or failed F008', text)
        plus_path.write_text(json.dumps(plus))

    def test_both_reports_must_describe_one_kernel(self):
        import json
        import runpy
        import tempfile
        combine = runpy.run_path(str(SCRIPT.with_name('summary.py')))['combine']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'hardware').mkdir()
            text, passed = combine(root, 'test', 'failure')
            self.assertFalse(passed)
            self.assertIn('Incomplete', text)
            case = dict(model='Plus', panel='panel', host='chamber', mode='iso', status='WARN')
            camera = dict(sha256='a' * 64, cases=[case])
            (root / 'results.json').write_text(json.dumps(camera))
            (root / 'summary.md').write_text('Camera checks')
            (root / 'hardware/hardware.md').write_text('Device checks')
            panel_path, panel, targets = self.panel_fixture(root, 'panel-contract', 'Creality K2 Pro')
            plus_path, plus, _ = self.panel_fixture(root, 'plus-panel-contract', 'Creality K2 Plus')
            for digest, status, jobs, expected in [('b', 'PASS', 'success', False),
                                                   ('a', 'FAIL', 'success', False),
                                                   ('a', 'PASS', 'failure', False),
                                                   ('a', 'PASS', 'success', True)]:
                devices = dict(sha256=digest * 64, cases=[dict(status=status)])
                (root / 'hardware/hardware.json').write_text(json.dumps(devices))
                text, passed = combine(root, 'test', jobs)
                self.assertEqual(passed, expected)
                self.assertIn('Startup flag', text)
            self.assertIn('All five rendered targets', text)
            for changed in (dict(visible_targets=0), dict(goodix_events=4),
                            dict(image_sha256='b' * 64), dict(panel_states=['panel-display-off']),
                            dict(targets=targets[:-1]),
                            dict(targets=[{**targets[0], 'pixel': [0, 0, 0]}] + targets[1:]),
                            dict(kernel_errors=['Kernel panic']),
                            dict(boot_model=['Creality K2']),
                            dict(panel_driver_enabled=False)):
                with self.subTest(changed=changed):
                    panel_path.write_text(json.dumps({**panel, **changed}))
                    text, passed = combine(root, 'test', 'success')
                    self.assertFalse(passed)
            panel_path.write_text(json.dumps(panel))
            self.assert_plus_mismatches(combine, root, plus_path, plus)
            panel_path.unlink()
            text, passed = combine(root, 'test', 'success')
            self.assertFalse(passed)
            self.assertIn('Missing, invalid or failed F012', text)
