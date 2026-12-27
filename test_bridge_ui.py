"""Exercise the real Tk controls with simulated devices and a silent worker."""
import json
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
from bridge_ui import DARK, LIGHT, palette
from i18n import get_language, set_language, tr


def endpoint(name, inputs=1, outputs=0, api=0):
    return dict(name=name, hostapi=api, max_input_channels=inputs, max_output_channels=outputs)


class BridgeUiTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'settings.json'
        self.path.write_text(json.dumps(dict(language='ko', host='192.168.0.50', other=True,
                                             input='USB · Windows WASAPI', buffer_ms=120)))
        self.devices = [endpoint('Other'), endpoint('USB'), endpoint('Headphones', 0, 2)]
        for mock in (patch.object(app, 'CONFIG', self.path),
                     patch.object(app.sd, 'query_devices', return_value=self.devices),
                     patch.object(app.sd, 'query_hostapis', return_value=[dict(name='Windows WASAPI')]),
                     patch.object(app.BoardStatus, 'poll', side_effect=AssertionError('Unexpected board poll')),
                     patch.object(app.messagebox, 'showerror', side_effect=AssertionError('Unexpected modal'))):
            mock.start()
            self.addCleanup(mock.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.ui = app.App(self.root, poll_board=False)
        self.addCleanup(lambda: self.ui.close())
        self.root.update_idletasks()

    def reopen(self):
        with patch.object(app.HeadsetClient, 'start', side_effect=AssertionError('No real connection')):
            self.ui.close()
            self.root = tk.Tk()
            self.root.withdraw()
            self.ui = app.App(self.root, poll_board=False)
            self.root.update_idletasks()
            return self.ui

    def choose_output(self, index):
        self.ui.output.current(index)
        self.ui.output.event_generate('<<ComboboxSelected>>')
        self.root.update_idletasks()

    def test_pick_headphones_then_close_without_connecting(self):
        cable = endpoint('CABLE Input', 0, 2)
        self.devices.insert(0, cable)
        ui = self.reopen()
        self.assertEqual(ui.output.get(), '')
        self.assertTrue(ui.button.instate(['disabled']))
        self.choose_output(1)
        self.assertIsNone(ui.client)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['output'], 'Headphones · Windows WASAPI')
        self.devices.insert(1, endpoint('HDMI', 0, 2))
        ui = self.reopen()
        self.assertEqual(ui.output.selected(), 'Headphones · Windows WASAPI · 4')
        self.devices.pop()
        ui.refresh()
        self.assertEqual(ui.output.get(), '')
        self.assertTrue(ui.button.instate(['disabled']))
        self.devices.append(endpoint('Headphones', 0, 2))
        ui.refresh()
        self.assertEqual(ui.output.selected(), 'Headphones · Windows WASAPI · 4')
        self.assertTrue(ui.saved['other'])

    def test_duplicate_output_requires_confirmation_after_restart_or_removal(self):
        self.devices.append(endpoint('Headphones', 0, 2))
        self.ui.refresh()
        self.choose_output(1)
        self.assertEqual(self.ui.output.selected(), 'Headphones · Windows WASAPI · 3')
        self.ui.refresh()
        self.assertEqual(self.ui.output.selected(), 'Headphones · Windows WASAPI · 3')
        self.devices.pop()
        self.ui.refresh()
        self.assertEqual(self.ui.output.selected(), '')
        self.assertEqual(self.reopen().output.selected(), '')
        self.choose_output(0)
        self.assertEqual(self.reopen().output.selected(), 'Headphones · Windows WASAPI · 2')

    def test_live_theme_preserves_session_gain_devices_tab_and_language(self):
        ui = self.ui
        client = ui.client = app.HeadsetClient('127.0.0.1', 1, 2)
        client.thread = SimpleNamespace(is_alive=lambda: True)
        client.phase = 'connected'
        ui.mic_scale.set(251)
        ui.tabs[1].invoke()
        mic, output = ui.input.selected(), ui.output.selected()
        popup = self.root.tk.call('ttk::combobox::PopdownWindow', ui.output)
        for colors in [DARK, LIGHT, DARK]:
            ui.theme_button.invoke()
            self.root.update_idletasks()
            self.assertIs(palette(self.root), colors)
            self.assertEqual(ui.mic_scale.cget('background').lower(), colors.panel.lower())
            self.assertEqual(self.root.tk.call(f'{popup}.f.l', 'cget', '-background'), colors.field)
            self.assertEqual((ui.input.selected(), ui.output.selected()), (mic, output))
            self.assertEqual(ui.panel, 1)
            self.assertIs(ui.client, client)
            self.assertFalse(client.stop_event.is_set())
            self.assertEqual(client.input_gain, 2.51)
            self.assertTrue(ui.output.instate(['disabled']))
        ui.language.set('English')
        ui.change_language()
        self.assertEqual(ui.theme_label.get(), 'Light mode')
        ui = self.reopen()
        self.assertIs(palette(self.root), DARK)
        self.assertEqual(ui.mic_volume.get(), 251)
        self.assertEqual(ui.language.get(), 'English')

    def test_missing_device_then_return_at_different_index(self):
        ui = self.ui
        self.assertEqual(ui.input.selected(), 'USB · Windows WASAPI · 1')
        usb = self.devices.pop(1)
        for _ in range(2):
            ui.refresh_button.invoke()
            self.assertEqual(ui.input.get(), '')
            self.assertTrue(ui.button.instate(['disabled']))
        self.devices.append(usb)
        ui.refresh_button.invoke()
        self.assertEqual(ui.input.selected(), 'USB · Windows WASAPI · 2')
        self.assertFalse(ui.button.instate(['disabled']))
        ui.host.set('192.168.1.')
        self.assertTrue(ui.button.instate(['disabled']))
        self.assertTrue(ui.host_entry.instate(['invalid']))
        ui.host.set('192.168.1.2')
        self.assertFalse(ui.button.instate(['disabled']))

    def test_connect_rechecks_routing_after_device_list_changes(self):
        ui = self.ui
        self.devices.insert(2, endpoint('Other out', 0, 2))
        with patch.object(app.HeadsetClient, 'start') as start:
            ui.button.invoke()
            start.assert_called_once()
            self.assertEqual(ui.client.output_device, 3)
            self.devices.pop()
            ui.button.invoke()
            start.assert_called_once()
            self.assertEqual(ui.output.get(), '')
            self.assertTrue(ui.button.instate(['disabled']))

    def test_failure_retry_mute_and_diagnostic_snapshot(self):
        ui = self.ui
        ui.board.host = '192.168.0.11'
        ui.board.data = {'usb_mode': 'apple'}
        def simulate_start(client):
            client.thread = SimpleNamespace(is_alive=lambda: not client.stop_event.is_set())
        with patch.object(app.HeadsetClient, 'start', simulate_start):
            ui.button.invoke()
            first = ui.client
            self.assertTrue(ui.input.instate(['disabled']))
            first.phase, first.error_kind = 'error', 'timeout'
            first.status = tr('보드 응답 없음: IP·같은 네트워크·양방향 펌웨어를 확인하세요.')
            first.stop()
            ui.update_display()
            self.assertEqual(ui.button.cget('text'), '다시 연결')
            ui.language.set('English')
            ui.change_language()
            self.assertEqual(ui.button.cget('text'), 'Reconnect')
            self.assertIn('Wi-Fi', ui.notice.get())
            ui.button.invoke()
            c = ui.client
            self.assertIsNot(c, first)
            self.assertEqual(c.returns.target_blocks, 12)
            self.assertEqual(c.input_device, 1)
            self.assertTrue(json.loads(self.path.read_text())['other'])
            c.phase = 'connected'
            c.returns.received, c.returns.lost, c.returns.underruns = 20, 2, 3
            c.returns.blocks = {0: bytes(960)}
            ui.input_mute.invoke()
            ui.output_mute.invoke()
            self.assertTrue(c.mic_muted and c.return_muted)
            self.assertEqual(ui.input_mute.cget('text'), 'Unmute')
            ui.tabs[2].invoke()
            self.assertEqual([v.get() for v in ui.metrics], ['10 ms', '20', '2', '3'])
            ui.button.invoke()
            ui.input.current(0)
            ui.host.set('192.168.0.88')
            path = self.path.with_name('report.json')
            with patch.object(app.filedialog, 'asksaveasfilename', return_value=str(path)):
                ui.diagnostics.invoke()
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(report['host'], '192.168.0.50')
            self.assertEqual(report['board_status']['host'], report['host'])
            self.assertIsNone(report['board_status']['status'])
            self.assertEqual(report['input'], 'USB · Windows WASAPI · 1')
            self.assertEqual(report['return_lost_at_playback'], 2)

    def test_linked_volume_does_not_echo_and_is_reset_between_sessions(self):
        ui = self.ui
        for db in (-17.5, -2):
            c = ui.client = app.HeadsetClient('127.0.0.1', 1, 2)
            c.thread = SimpleNamespace(is_alive=lambda: True)
            c.listening.linked, c.listening.changes, c.listening.db = True, 1, db
            ui.update_display()
            self.assertEqual(ui.volume_scale.get(), 100 + 2 * db)
            self.assertFalse(c.listening.pending)
            ui.volume_scale.set(70)
            self.assertTrue(c.listening.pending)
            c.thread = None
            ui.update_display()
            self.assertEqual(ui.volume_label.get(), '70%')

    def test_tabs_keep_selections_and_switch_language(self):
        ui = self.ui
        ui.language.set('English')
        ui.change_language()
        for index, tab in enumerate(ui.tabs):
            tab.invoke()
            self.assertEqual(ui.panel, index)
            self.assertEqual(ui.input.selected(), 'USB · Windows WASAPI · 1')
            self.assertEqual(ui.buffer_ms.get(), '120')
            self.assertNotRegex(tab.cget('text'), '[가-힣]')
        self.assertIsNone(ui.client)
        self.assertTrue(ui.diagnostics.instate(['disabled']))


if __name__ == '__main__':
    unittest.main()
