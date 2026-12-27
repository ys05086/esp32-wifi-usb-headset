"""Exercise playout deadlines with synthetic packets, never an audio stream."""
import struct
import unittest
from unittest.mock import patch

import numpy as np

from audio_format import PCMConverter
from client import HeadsetClient
from protocol import FRAMES, HEADER, LevelReader, ReturnBuffer


def pcm(marker):
    return struct.pack('<h', marker) * FRAMES


def packet(buffer, sequence, marker):
    return HEADER.pack(b'VSR1', buffer.session, sequence & 0xffffffff, FRAMES, 0) + pcm(marker)


class PlaybackBufferTests(unittest.TestCase):
    def test_packet_five_ms_before_deadline_survives_real_playback(self):
        for ms in (40, 80, 120):
            with self.subTest(buffer=ms), patch('protocol.time.monotonic') as clock:
                client = HeadsetClient('127.0.0.1', None, None, ms)
                b = client.returns
                count = b.target_blocks
                for n in list(range(count - 1)) + [count]:
                    self.assertTrue(b.push(packet(b, n, n + 1), 1 + n * .01))
                out = np.empty((FRAMES, 2), dtype='<i2')
                for n in range(count + 2):
                    now = 1 + (count + n) * .01
                    clock.return_value = now
                    if n == count - 1:
                        self.assertTrue(b.push(packet(b, n, n + 1), now - .005))
                    if n:
                        self.assertTrue(b.push(packet(b, count + n, count + n + 1), now - .001))
                    client.playback(out, FRAMES, None, None)
                    self.assertEqual(out.tobytes(), pcm(n + 1) * 2)
                self.assertEqual((b.lost, b.late, b.underruns, b.reordered), (0, 0, 0, 1))

    def test_real_loss_has_one_silent_slot_and_no_replay(self):
        b = ReturnBuffer(7, 40)
        reader = LevelReader(b)
        for n in [0, 1, 2, 4, 5]:
            b.push(packet(b, n, n + 1), 1)
        self.assertEqual([reader.read(1.04) for _ in range(5)], [pcm(n) for n in (1, 2, 3, 0, 5)])
        self.assertFalse(b.push(packet(b, 3, 4), 1.05))
        self.assertEqual((b.lost, b.late, b.underruns), (1, 1, 1))

    def test_reversed_start_across_wrap_and_duplicate(self):
        b = ReturnBuffer(7, 40)
        for n in [0, -1, 1, 2]:
            self.assertTrue(b.push(packet(b, n, n + 2), 1))
        self.assertFalse(b.push(packet(b, 0, 42), 1))
        self.assertEqual([b.read(1.01) for _ in range(4)], [pcm(n) for n in range(1, 5)])
        self.assertFalse(b.push(packet(b, -1, 9), 1.02))
        self.assertEqual((b.reordered, b.duplicates, b.late), (1, 1, 1))

    def test_overrun_keeps_only_latest_contiguous_window(self):
        b = ReturnBuffer(7, 80)
        for n in range(21):
            b.push(packet(b, n - 18, n + 1), 1)
        self.assertEqual((b.queued_ms, b.discarded), (80, 13))
        self.assertEqual([b.read(1.01) for _ in range(8)], [pcm(n) for n in range(14, 22)])
        b.push(packet(b, 4, 22), 1.02)
        b.push(packet(b, 100, 100), 1.03)
        self.assertEqual(b.read(1.04), pcm(0))
        self.assertEqual(b.queued_ms, 10)
        self.assertFalse(b.push(packet(b, 4, 22), 1.05))

    def test_outage_is_not_played_twice_after_refill(self):
        b = ReturnBuffer(7, 80)
        reader = LevelReader(b)
        for n in range(8):
            b.push(packet(b, n, n + 1), 1)
        for n in range(13):
            self.assertEqual(reader.read(1 + n * .01), pcm(n + 1 if n < 8 else 0))
        for n in range(13, 21):
            now = 1 + n * .01
            b.push(packet(b, n, n + 1), now)
            self.assertEqual(reader.read(now), pcm(14 if n == 20 else 0))
        self.assertEqual((b.underruns, b.lost, b.queued_ms), (1, 5, 70))

    def test_no_filter_or_reader_tail_after_expiry(self):
        for rate in (44100, 48000, 96000):
            with self.subTest(rate=rate), patch('protocol.time.monotonic') as clock:
                client = HeadsetClient('127.0.0.1', None, None)
                client.output_rate = rate
                client.playback_converter = PCMConverter(48000, rate)
                b = client.returns
                clock.return_value = 1
                for n in range(12):
                    b.push(packet(b, n, 3000), 1)
                out = np.empty((rate // 100, 2), dtype='<i2')
                for _ in range(2):
                    client.playback(out, len(out), None, None)
                    self.assertTrue(out.any())
                clock.return_value = 1.4
                for _ in range(3):
                    client.playback(out, len(out), None, None)
                    self.assertFalse(out.any())
                self.assertEqual((b.queued_ms, b.primed), (0, False))
                self.assertFalse(b.push(HEADER.pack(b'VSR1', 0, 0, FRAMES, 0) + pcm(10), 1.41))
                self.assertTrue(b.push(packet(b, 0, 20), 1.41))
                self.assertAlmostEqual(b.max_gap_ms, 410)

    def test_interpolation_residue_cannot_cross_a_sequence_reset(self):
        b = ReturnBuffer(7, 40)
        reader = LevelReader(b)
        for n in range(4):
            b.push(packet(b, n, 111), 1)
        reader.read(1.01)
        reader.adjust = -5
        reader.read(1.02)
        self.assertTrue(len(reader.pending))
        for n in range(50, 54):
            b.push(packet(b, n, 222), 1.03)
        self.assertEqual(reader.read(1.04), pcm(222))
        self.assertEqual((len(reader.pending), reader.adjust, reader.rate), (0, 0, 0))

    def test_punctual_stream_remains_bit_exact_across_control_windows(self):
        rng = np.random.default_rng(42)
        blocks = [x.tobytes() for x in rng.integers(-32768, 32768, (512, FRAMES), dtype='<i2')]
        for ms in (40, 80, 120):
            b = ReturnBuffer(7, ms)
            reader = LevelReader(b)
            for n, block in enumerate(blocks):
                now = 1 + n * .01
                b.push(HEADER.pack(b'VSR1', 7, n, FRAMES, 0) + block, now)
                if n >= b.target_blocks - 1:
                    self.assertEqual(reader.read(now), blocks[n - b.target_blocks + 1])
            self.assertEqual((reader.removed, reader.added, b.underruns, b.lost), (0, 0, 0, 0))

    def test_low_buffer_tracks_slow_device_from_startup(self):
        b = ReturnBuffer(7, 40)
        reader = LevelReader(b)
        seq = 0
        for tick in range(1200):
            now = 1 + tick * .01
            while (at := 1.001 + seq / 98) <= now:
                b.push(packet(b, seq, 1000), at)
                seq += 1
            output = reader.read(now)
            if tick >= 4:
                self.assertEqual(output, pcm(1000))
        self.assertEqual((b.underruns, b.lost, b.discarded), (0, 0, 0))
        self.assertLess(reader.rate_ppm, -15000)
