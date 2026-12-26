# SPDX-License-Identifier: GPL-3.0-only
"""Check Moonraker port selection and published K2 OpenKlipper fields."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('openklipper_baseline', ROOT / 'shared/baseline.py')
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


class OpenKlipper(unittest.TestCase):
    def test_mcu_versions_use_loopback_fallback_only_on_refusal(self):
        client = Mock()
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({'result': {'status': {
            'mcu': {'mcu_version': 'v1.2'}, 'mcu nozzle_mcu': {'mcu_version': 'v1.3'}}}}).encode()
        with patch('http.client.HTTPConnection', side_effect=[ConnectionRefusedError(), client]) as connect:
            self.assertEqual(baseline.Stock().reported_versions(), {'mcu': 'v1.2', 'mcu nozzle_mcu': 'v1.3'})
            self.assertEqual([c.args for c in connect.call_args_list], [('127.0.0.1', 7125), ('127.0.0.1', 7126)])
        for port in (7125, 7126):
            with patch('http.client.HTTPConnection', return_value=client) as connect:
                response.status = 503
                self.assertEqual(baseline.local_mcu_versions(port), {})
                connect.assert_called_once_with('127.0.0.1', port, timeout=2)

    def test_stock_never_receives_openklipper_queries(self):
        stock = Mock(port=7125)
        with patch.object(baseline, 'moonraker_connection', return_value=stock) as connect:
            baseline.add_openklipper_details(baseline.Stock(), {})
        connect.assert_called_once_with(7125)
        stock.request.assert_not_called()
        stock.close.assert_called_once_with()

    def test_openklipper_queries_stay_on_fallback_port(self):
        client = Mock(port=7126)
        response = client.getresponse.return_value
        response.status = 200
        response.read.side_effect = [
            b'{"result":{"status":{"k2_motor_bus":{"motors_ready":true}}}}',
            b'{"result":{"status":{"configfile":{"config":{"k2_motor_bus":{"serial":"/dev/ttyS5"}}}}}}']
        fields = {}
        with patch.object(baseline, 'moonraker_connection',
                          side_effect=[ConnectionRefusedError(), client, client]) as connect:
            baseline.add_openklipper_details(baseline.Stock(), fields)
        self.assertEqual([call.args[0] for call in connect.call_args_list], [7125, 7126, 7126])
        self.assertEqual(fields['RS-485 interface'], '/dev/ttyS5')
        self.assertEqual(fields['Motor controller (Klipper)'], 'K2 OpenKlipper, ready')

    def test_report_only_uses_allowlisted_published_data(self):
        status = {'k2_motor_bus': {'motors_ready': True, 'motors': {'x': True, 'e': True, 'private': True}},
                  'k2_cfs': {'online': True, 'firmware': '1.5.3', 'sn': 'private'},
                  'k2_belt_tension': {'x': {'hw': '00ab', 'sw': '0102'}, 'y': {'hw': 'private'}}}
        config = {'configfile': {'config': {'k2_motor_bus': {'serial': '/dev/ttyS5'}}}}
        values = {'CFSs (stock cache)': 'no entries'}
        with patch.object(baseline, 'openklipper_status', side_effect=[status, config]):
            baseline.add_openklipper_details(baseline.Stock(), values)
        self.assertEqual(values['CFS T1 (Klipper)'], 'connected, firmware 1.5.3')
        self.assertNotIn('CFSs (stock cache)', values)
        self.assertIn('initialized X, E', values['Motor controller (Klipper)'])
        self.assertIn('firmware 0102', values['Belt X (Klipper)'])
        self.assertIn('no saved reading', values['Belt Y (Klipper)'])
        self.assertEqual(values['RS-485 interface'], '/dev/ttyS5')
        self.assertNotIn('private', '\n'.join(baseline.inventory_lines(values)))

    def test_missing_optional_data_never_replaces_stock_readings(self):
        values = {'model': 'F008', 'CFSs (stock cache)': 'cfs0_000_142'}
        for response in ({}, {'k2_motor_bus': None}, OSError('private')):
            with patch.object(baseline, 'openklipper_status', side_effect=[response]):
                baseline.add_openklipper_details(baseline.Stock(), values)
        self.assertEqual(values, {'model': 'F008', 'CFSs (stock cache)': 'cfs0_000_142'})
        offline = baseline.openklipper_details({'k2_cfs': {'online': False, 'firmware': '1.2.2'}})
        self.assertNotIn('1.2.2', str(offline))
        online = baseline.openklipper_details({'k2_cfs': {'online': True, 'firmware': '1.2.2'}})
        self.assertTrue(baseline.cfs_warning(online))
