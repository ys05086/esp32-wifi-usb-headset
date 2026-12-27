"""Offline checks for device selection, recovery guidance and diagnostic exports."""
import json
from queue import Queue
from types import SimpleNamespace
import unittest

from bridge_model import (aac_wait_ms, device_choices, device_key, recovery_hint,
                          select_device, session_report)
from i18n import get_language, set_language, tr


class DeviceChoiceTests(unittest.TestCase):
    def test_wasapi_first_but_keep_virtual_cables_and_original_indices(self):
        apis = [{'name': name} for name in ('MME', 'Windows WASAPI', 'Windows WDM-KS')]
        devices = [
            dict(name=name, hostapi=api, max_input_channels=inputs, max_output_channels=outputs)
            for name, api, inputs, outputs in [
                ('마이크', 0, 2, 0), ('Cable', 2, 0, 2), ('헤드셋', 1, 1, 2),
                ('마이크', 1, 2, 0), ('Speaker', 1, 0, 2), ('Unused', 1, 0, 0),
            ]
        ]
        inputs, outputs = device_choices(devices, apis)
        self.assertEqual(list(inputs.values()), [2, 3, 0])
        self.assertEqual(list(outputs.values()), [2, 4, 1])
        self.assertEqual(select_device(inputs, '', ''), '헤드셋 · Windows WASAPI · 2')
        self.assertEqual(select_device(outputs, '', 'Cable · Windows WDM-KS'),
                         'Cable · Windows WDM-KS · 1')

    def test_selection_survives_index_changes_and_names_with_separators(self):
        key = 'USB · 방송 {1} · Windows WASAPI'
        choices = {'USB · 방송 {1} · MME · 8': 8, key + ' · 3': 3, key + ' · 5': 5}
        self.assertEqual(device_key(key + ' · 12'), key)
        self.assertEqual(select_device(choices, '', key), key + ' · 3')
        self.assertEqual(select_device(choices, key + ' · 8', ''), key + ' · 3')
        self.assertEqual(select_device(choices, key + ' · 5', key), key + ' · 5')

    def test_missing_mic_cannot_silently_switch_to_another_input(self):
        choices = {'Mic · MME · 2': 2}
        self.assertEqual(select_device(choices, '', 'Mic · Windows WASAPI'), '')
        self.assertEqual(select_device(choices, 'USB · MME · 2', 'Mic · MME'), '')
        self.assertEqual(select_device({}, '', ''), '')


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        set_language('ko')

    def test_recovery_hints_follow_error_kind_and_language(self):
        for kind, keyword in [('network', 'Wi-Fi'), ('timeout', 'Wi-Fi'), ('input', '마이크'),
                              ('output', '출력'), ('quality', 'PCM'), ('other', '오류')]:
            with self.subTest(kind=kind):
                set_language('ko')
                hint = recovery_hint(kind)
                self.assertIn(keyword, hint)
                set_language('en')
                english = recovery_hint(kind)
                self.assertTrue(english)
                self.assertNotRegex(english, '[가-힣]')
                self.assertEqual(english, tr(hint))

    def test_aac_wait_includes_only_codec_and_outbound_path(self):
        client = SimpleNamespace(quality_report={}, outbound=Queue(), captured=Queue(),
                                 returns=SimpleNamespace(queued_ms=80))
        self.assertEqual(aac_wait_ms(client), 0)
        client.captured.put(bytes(960))
        client.outbound.put(bytes(960))
        client.outbound.put(bytes(960))
        client.quality_report['pending_ms'] = 21.25
        self.assertEqual(aac_wait_ms(client), 51.25)
        self.assertEqual((client.captured.qsize(), client.outbound.qsize()), (1, 2))

    def test_json_keeps_session_devices_and_distinguishes_target_queue_and_loss(self):
        quality = dict(mode='aac', sample_rate=24000, bitrate_kbps=64)
        client = SimpleNamespace(
            host='127.0.0.1', status=tr('AAC 처리 실패: {v0}', v0='codec {1}'),
            phase='error', error_kind='quality', input_rate=44100, output_rate=48000,
            input_gain=1.5, input_clipped_samples=12, capture_errors=1, playback_errors=2,
            returns=SimpleNamespace(target_blocks=12, queued_ms=70, received=620, lost=4,
                                    underruns=3, late=1, reordered=2, discarded=0, duplicates=4, max_gap_ms=52.128),
            sent=630, board_received=622, board_underruns=5, board_return_drops=6, input_drops=7,
            capture_overflow_drops=2, capture_expired_drops=1, send_stale_drops=1, send_pressure_drops=2,
            socket_blocked_drops=1,
            level=SimpleNamespace(rate_ppm=3.8, removed=9, added=0, adjust=1),
            quality=SimpleNamespace(to_dict=lambda: quality), quality_report={'pending_ms': 12.5},
            quality_drops=2, send_underruns=3, captured=Queue(),
            listening=SimpleNamespace(linked=True, db=-17.5, by_pc=False, phone_sets=True))
        board = {'host': client.host, 'status': {'usb_mode': 'standard'}}
        set_language('en')
        data = session_report(client, board, '입력 {USB}', '헤드셋')
        report = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
        expected = {
            'input': '입력 {USB}', 'output': '헤드셋', 'status': 'AAC processing failed: codec {1}',
            'host': client.host, 'phase': 'error', 'error_kind': 'quality',
            'input_rate': 44100, 'output_rate': 48000, 'microphone_volume_percent': 150,
            'microphone_gain_overrange_samples': 12, 'target_buffer_ms': 120, 'queued_ms': 70,
            'return_received': 620, 'return_lost_at_playback': 4, 'return_underruns': 3,
            'return_late': 1, 'return_reordered': 2, 'return_discarded': 0,
            'max_return_arrival_gap_ms': 52.13, 'capture_device_errors': 1,
            'playback_device_errors': 2, 'sent': 630, 'board_received': 622,
            'board_mic_underruns': 5, 'board_return_drops': 6, 'capture_queue_drops': 7,
            'return_duplicates': 4, 'capture_overflow_drops': 2, 'capture_expired_drops': 1,
            'send_stale_drops': 1, 'send_pressure_drops': 2, 'socket_blocked_drops': 1,
            'listen_rate_ppm': 4, 'listen_frames_removed': 9, 'listen_frames_added': 0, 'listen_step': 1,
            'aac_queue_drops': 2, 'send_queue_underruns': 3,
            'outbound_quality': quality, 'aac_processing': {'pending_ms': 12.5}, 'board_status': board,
            'listening_level': dict(linked=True, db=-17.5, set_by_pc=False, phone_sets_volume=True),
        }
        for key, value in expected.items():
            self.assertEqual(report[key], value, key)


if __name__ == '__main__':
    unittest.main()
