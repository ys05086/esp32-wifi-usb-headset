"""Exercise the mapped microphone display with synthetic PCM and no device I/O."""
from collections import deque
import json
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import app
from bridge_ui import palette, px
from i18n import get_language, set_language, tr


class MicWaveTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = Path(directory.name) / 'settings.json'
        config.write_text(json.dumps({'language': 'ko', 'theme': 'light'}), encoding='utf-8')
        devices = [
            dict(name='Mic', hostapi=0, max_input_channels=1, max_output_channels=0),
            dict(name='Phones', hostapi=0, max_input_channels=0, max_output_channels=2),
        ]
        for mock in (patch.object(app, 'CONFIG', config),
                     patch.object(app.sd, 'query_devices', return_value=devices),
                     patch.object(app.sd, 'query_hostapis', return_value=[dict(name='Windows WASAPI')]),
                     patch.object(app.BoardStatus, 'poll', side_effect=AssertionError('Unexpected board poll')),
                     patch.object(app.HeadsetClient, 'start', side_effect=AssertionError('Unexpected audio worker'))):
            mock.start()
            self.addCleanup(mock.stop)

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.attributes('-alpha', 0)
        self.ui = app.App(self.root, poll_board=False)
        self.addCleanup(self.close_ui)
        self.wave = self.ui.mic_wave
        self.root.deiconify()
        self.root.update()
        self.assertTrue(self.wave.winfo_ismapped())
        self.client = app.HeadsetClient('127.0.0.1', 0, 1)

    def close_ui(self):
        if self.ui is not None:
            self.ui.close()
            self.ui = None

    def connect(self):
        self.client.thread = SimpleNamespace(is_alive=lambda: True)
        self.client.phase = 'connected'
        self.ui.client = self.client
        self.ui.update_display()
        self.root.update()
        self.assert_measuring()

    def assert_measuring(self):
        self.assertIs(self.wave.source, self.client)
        self.assertIsInstance(self.client.mic_peaks, deque)
        self.assertEqual(self.client.mic_peaks.maxlen, 40)
        self.assertIsNotNone(self.wave.timer)
        self.assertIn(self.wave.timer, self.root.tk.call('after', 'info'))

    def assert_paused(self):
        self.assertIsNone(self.wave.source)
        self.assertIsNone(self.wave.timer)
        self.assertIsNone(self.client.mic_peaks)

    def readout(self):
        self.wave.refresh()
        return self.wave.itemcget(self.wave.readout, 'text')

    def feed(self, sample):
        self.client.capture(np.full((480, 1), sample, dtype=np.int16), 480, None, None)

    def bars(self):
        self.wave.refresh()
        bars = [self.wave.coords(item) for item in self.wave._bars]
        self.assertEqual(len(bars), 75)
        self.assertEqual(self.wave._half, px(self.wave, 18))
        for x1, top, x2, bottom in bars:
            self.assertEqual(x1, x2)
            # A one-pixel center line can leave one extra pixel below the axis.
            self.assertAlmostEqual(top + bottom, 2 * self.wave._mid, delta=1)
            self.assertLessEqual(bottom - top, 2 * self.wave._half + 1)
        return [x1 for x1, _, _, _ in bars], [bottom - top for _, top, _, bottom in bars]

    def test_fixed_columns_and_center_peak_follow_signal_level(self):
        self.connect()
        self.feed(0)
        xs, flat = self.bars()
        self.assertEqual(xs, sorted(set(xs)))
        self.assertLessEqual(max(flat), 1)
        self.assertEqual(min(flat), max(flat))
        self.feed(1000)
        quiet_xs, quiet = self.bars()
        self.feed(-30000)
        loud_xs, loud = self.bars()
        self.assertEqual(quiet_xs, xs)
        self.assertEqual(loud_xs, xs)
        center = len(xs) // 2
        self.assertGreater(quiet[center], flat[center])
        self.assertGreater(loud[center], quiet[center])
        self.assertGreater(loud[center], max(loud[0], loud[-1]))

    def test_steady_input_does_not_scroll_or_animate(self):
        self.connect()
        for _ in range(40):
            self.feed(12000)
        steady = self.bars()
        self.assertGreater(max(steady[1]), 1)
        for _ in range(5):
            self.feed(12000)
            self.assertEqual(self.bars(), steady)

    def test_silence_and_stale_capture_both_restore_flat_line(self):
        self.connect()
        self.feed(0)
        flat = self.bars()
        self.feed(24000)
        self.assertNotEqual(self.bars(), flat)
        for _ in range(40):
            self.feed(0)
        self.assertEqual(self.bars(), flat)
        self.feed(24000)
        self.assertNotEqual(self.bars(), flat)
        self.client.last_capture -= 1.0
        self.assertEqual(self.bars(), flat)

    def test_post_gain_absolute_peak_and_clip_boundary(self):
        self.assert_paused()
        self.assertEqual(self.readout(), tr('연결 대기'))
        self.connect()
        self.ui.mic_scale.set(200)
        # The 10 ms gain ramp reaches 200% at the end of this block.
        self.feed(-16384)
        self.assertEqual(self.client.mic_peaks[-1], 32768.0)
        self.assertIn('dBFS', self.readout())
        self.feed(-16385)
        self.assertEqual(self.client.mic_peaks[-1], 32770.0)
        self.assertEqual(self.readout(), tr('입력 초과'))
        self.assertEqual(self.wave.itemcget(self.wave.readout, 'fill').lower(),
                         palette(self.wave).error.lower())

    def test_mute_discards_history_and_unmute_starts_empty(self):
        self.connect()
        self.feed(8000)
        self.assertIn('dBFS', self.readout())
        timer = self.wave.timer
        self.ui.input_mute.invoke()
        self.root.update()
        self.assertTrue(self.client.mic_muted)
        self.assert_paused()
        self.assertNotIn(timer, self.root.tk.call('after', 'info'))
        self.feed(16000)
        self.assertEqual(self.readout(), tr('음소거 중'))
        self.assert_paused()
        self.ui.input_mute.invoke()
        self.root.update()
        self.assert_measuring()
        self.assertFalse(self.client.mic_peaks)

    def test_other_tabs_unmapped_window_and_disconnection_stop_sampling(self):
        self.connect()
        for panel in (1, 2):
            self.ui.tabs[panel].invoke()
            self.root.update()
            self.assert_paused()
            self.ui.tabs[0].invoke()
            self.root.update()
            self.assert_measuring()
        self.root.withdraw()
        self.root.update()
        self.assert_paused()
        self.root.deiconify()
        self.root.update()
        self.assert_measuring()
        self.client.thread = None
        self.client.phase = 'stopped'
        self.ui.update_display()
        self.root.update()
        self.assert_paused()

    def test_theme_and_language_refresh_the_existing_canvas(self):
        self.connect()
        background = self.wave.cget('background')
        self.ui.theme_button.invoke()
        self.root.update()
        self.assertNotEqual(self.wave.cget('background'), background)
        self.assert_measuring()
        self.ui.input_mute.invoke()
        self.root.update()
        korean = self.readout()
        self.ui.language.set('English')
        self.ui.change_language()
        self.root.update()
        self.assertEqual(self.readout(), tr('음소거 중'))
        self.assertNotEqual(self.readout(), korean)
        self.assert_paused()
        self.assertFalse(self.client.stop_event.is_set())

    def test_close_releases_source_and_cancels_pending_callback(self):
        self.connect()
        timer = self.wave.timer
        self.close_ui()
        self.assert_paused()
        self.assertNotIn(timer, self.root.tk.call('after', 'info'))


if __name__ == '__main__':
    unittest.main()
