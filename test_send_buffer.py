"""Exercise the actual PC sender with a deterministic clock and no hardware."""
import struct
import threading
import unittest
from unittest.mock import patch

import numpy as np
from audio_quality import QualitySettings
from client import HeadsetClient
from protocol import microphone


def pcm(value):
    return struct.pack('<h', value) * 480


class SendBufferTests(unittest.TestCase):
    def setUp(self):
        self.client = HeadsetClient('127.0.0.1', 1, 2)
        for name in ('sys', 'socket', 'select', 'time', 'endpoint_format', 'sd', 'AACProcessor', 'threading'):
            mock = patch('client.' + name)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())
        self.sys.platform = 'offline'
        self.threading.Event.side_effect = threading.Event
        self.endpoint_format.return_value = (48000, 1)
        self.clock = 0.0
        # Model the bundled Windows runtime's coarse millisecond clock.
        self.time.monotonic.side_effect = lambda: int(self.clock * 64) / 64
        self.time.perf_counter.side_effect = lambda: self.clock
        self.packets = []
        self.socket.socket.return_value.send.side_effect = self.record

    def record(self, data):
        if len(data) == 976:
            self.packets.append((self.clock, data))

    def feed(self, value):
        self.client.capture(np.full((480, 1), value, dtype='<i2'), 480, None, None)

    def drive(self, count, stall=0.0, on_wait=None):
        def wait(read, write, errors, timeout):
            nonlocal stall
            if len(self.packets) >= count:
                self.client.stop()
            else:
                self.clock += timeout + stall
                stall = 0
                if on_wait:
                    on_wait()
                if len(self.packets) % 100 == 0:
                    ack = struct.pack('<4sIIIII', b'VSA2', len(self.packets), 0, 0, 0, 0)
                    self.socket.socket.return_value.recv.side_effect = [ack, BlockingIOError()]
                    return read, [], []
            return [], [], []

        self.select.select.side_effect = wait
        self.client.run()
        self.assertEqual(self.client.phase, 'stopped', self.client.status)
        self.assertEqual(len(self.packets), count)
        c = self.client
        self.assertEqual(c.input_drops, c.capture_overflow_drops + c.capture_expired_drops + c.send_stale_drops +
                         c.send_pressure_drops + c.socket_blocked_drops)

    def values(self):
        return [struct.unpack_from('<h', data, 16)[0] for _, data in self.packets]

    def times_ms(self):
        return [round(at * 1000, 4) for at, _ in self.packets]

    def test_normal_pcm_bytes_sequence_and_cadence(self):
        self.feed(1)
        self.drive(100, on_wait=lambda: self.feed(1 + len(self.packets)))
        self.assertEqual(self.times_ms(), list(range(0, 1000, 10)))
        for i, (_, data) in enumerate(self.packets):
            self.assertEqual(data, microphone(self.client.session, i, pcm(i + 1)))
        self.assertEqual(self.client.input_drops, 0)
        self.assertEqual(self.client.send_underruns, 0)

    def test_short_stall_recovers_clock_without_burst_or_loss(self):
        for i in range(1, 11):
            self.feed(i)
        self.drive(10, stall=.030)
        self.assertEqual(self.values(), list(range(1, 11)))
        times = self.times_ms()
        self.assertEqual(times[:2], [0, 40])
        self.assertTrue(all(b - a >= 5 for a, b in zip(times, times[1:])))
        self.assertEqual(times[-2:], [80, 90])
        self.assertEqual(self.client.input_drops, 0)

    def test_stall_does_not_discard_more_than_missed_slots(self):
        for i in range(1, 12):
            self.feed(i)
        self.drive(3, stall=.031)
        self.assertEqual(self.times_ms(), [0, 41, 51])
        self.assertEqual(self.values(), [1, 5, 6])
        self.assertEqual(self.client.send_stale_drops, 3)

    def test_overflow_then_long_pause_keeps_fresh_pcm(self):
        self.feed(1)

        def overflow():
            for i in range(2, 25):
                self.feed(i)

        self.drive(2, stall=.220, on_wait=overflow)
        self.assertEqual(self.values(), [1, 23])
        self.assertEqual(self.client.captured.get_nowait(), pcm(24))
        self.assertEqual(self.client.capture_overflow_drops, 3)
        self.assertEqual(self.client.send_stale_drops, 18)

    def test_full_batch_alone_is_not_persistent_pressure(self):
        for i in range(1, 21):
            self.feed(i)
        self.drive(20)
        self.assertEqual(self.values(), list(range(1, 21)))
        self.assertEqual(self.client.input_drops, 0)

    def test_resume_without_new_capture_does_not_replay_expired_speech(self):
        for i in (1, 2, 3):
            self.feed(i)
        self.drive(3, stall=.400)
        self.assertEqual(self.values(), [1, 0, 0])
        self.assertEqual(self.client.send_stale_drops, 2)

    def test_capture_resumes_before_sender_after_suspension(self):
        for i in (1, 2, 3):
            self.feed(i)
        self.drive(3, stall=.400, on_wait=lambda: self.feed(3 + len(self.packets)))
        self.assertEqual(self.values(), [1, 4, 5])
        self.assertEqual(self.client.capture_expired_drops, 2)

    def test_sustained_saturation_drains_gradually_and_stops(self):
        for i in range(1, 21):
            self.feed(i)
        self.drive(900, on_wait=lambda: self.feed(20 + len(self.packets)))
        samples = self.values()
        skips = [i for i in range(1, len(samples)) if samples[i] != samples[i-1] + 1]
        self.assertEqual(skips, list(range(9, 760, 50)))
        self.assertEqual(self.client.send_pressure_drops, 16)
        self.assertEqual(self.client.outbound.qsize(), 3)
        self.assertEqual(self.client.send_underruns, 0)
        self.assertEqual(self.times_ms(), list(range(0, 9000, 10)))

    def test_capture_flush_between_pressure_check_and_dequeue(self):
        for i in range(1, 21):
            self.feed(i)
        buffer = self.client.outbound
        dequeue = buffer.get_nowait

        def flush_on_tenth_tick():
            if len(self.packets) == 9:
                while not buffer.empty():
                    dequeue()
            return dequeue()

        with patch.object(buffer, 'get_nowait', side_effect=flush_on_tenth_tick):
            self.drive(11, on_wait=lambda: self.feed(20 + len(self.packets)))
        self.assertEqual(self.values()[-2:], [0, 30])
        self.assertEqual(self.client.send_pressure_drops, 0)

    def test_large_stall_keeps_resampler_startup_reserve(self):
        self.endpoint_format.side_effect = [(44100, 1), (48000, 1)]

        def prime():
            for i in range(1, 5):
                self.client.outbound.put_nowait(pcm(i))

        self.drive(2, stall=.060, on_wait=prime)
        self.assertEqual(self.values(), [0, 1])
        self.assertEqual(self.client.input_drops, 0)
        self.assertEqual(self.client.send_underruns, 0)

    def test_no_data_and_blocked_socket_have_separate_counts(self):
        def send(data):
            self.record(data)
            if len(self.packets) == 1:
                raise BlockingIOError()

        self.socket.socket.return_value.send.side_effect = send
        self.drive(3)
        self.assertEqual(self.values(), [0, 0, 0])
        self.assertEqual(self.client.socket_blocked_drops, 1)
        self.assertEqual(self.client.send_underruns, 3)
        self.assertEqual(self.client.sent, 2)
        self.assertEqual(self.client.input_drops, 1)

    def test_aac_priming_and_live_mute_with_queued_output(self):
        quality = QualitySettings('aac', 16000, 64)
        c = self.client = HeadsetClient('127.0.0.1', 1, 2, quality=quality)
        for i in range(1, quality.prime_blocks):
            c.outbound.put_nowait(pcm(i))

        def update():
            if len(self.packets) == 1:
                c.outbound.put_nowait(pcm(quality.prime_blocks))
            c.mic_muted = len(self.packets) == 2

        self.drive(4, stall=.045, on_wait=update)
        self.assertEqual(self.values(), [0, 1, 0, 3])
        self.assertEqual(c.send_underruns, 0)
        self.assertEqual(c.input_drops, 0)


if __name__ == '__main__':
    unittest.main()
