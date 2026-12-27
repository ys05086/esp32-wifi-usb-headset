"""Exercise the real connection loop with a simulated clock, audio and UDP."""
import struct
import unittest
from unittest.mock import PropertyMock, patch

from audio_quality import QualitySettings
from client import HeadsetClient
from i18n import get_language, set_language, tr


class ClientStateTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        set_language('ko')
        self.client = HeadsetClient('127.0.0.1', 1, 2)
        # Replace modules in client only. No Windows timer, COM, driver, codec
        # or socket is used, and each test runs the worker synchronously.
        for name in ('sys', 'socket', 'select', 'time', 'endpoint_format', 'sd', 'AACProcessor'):
            mock = patch('client.' + name)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())
        self.sys.platform = 'offline'
        self.sock = self.socket.socket.return_value
        self.endpoint_format.return_value = (48000, 1)
        self.time.perf_counter.return_value = 1
        self.select.select.side_effect = AssertionError('unexpected network poll')

    def test_ack_delay_recovery_and_stop(self):
        client = self.client
        self.assertEqual(client.phase, 'starting')
        ack = struct.pack('<4sIIIII', b'VSA2', 12, 0, 0, 0, 0)
        self.sock.recv.side_effect = [ack, BlockingIOError(), ack, BlockingIOError()]
        phases = []

        def receive(*args):
            phases.append(client.phase)
            # Advance the clock after the first ACK, then let the next
            # iteration observe the gap before another ACK arrives.
            if len(phases) == 2:
                self.time.perf_counter.return_value += 2.1
            if len(phases) >= 5:
                client.stop()
            return ([self.sock] if len(phases) in (1, 4) else [], [], [])

        self.select.select.side_effect = receive
        client.run()
        self.assertEqual(phases, ['waiting', 'connected', 'connected', 'delayed', 'connected'])
        self.assertEqual(client.phase, 'stopped')
        self.assertIsNone(client.error_kind)
        self.assertEqual(client.board_received, 12)
        self.sock.close.assert_called_once()

    def test_timeout_can_be_translated_after_failure(self):
        def no_response(*args):
            self.time.perf_counter.return_value += 8.1
            return [], [], []

        self.select.select.side_effect = no_response
        self.client.run()
        self.assertEqual(self.client.phase, 'error')
        self.assertEqual(self.client.error_kind, 'timeout')
        self.assertIn('보드 응답 없음', self.client.status)
        set_language('en')
        self.assertIn('No board response', tr(self.client.status))

    def test_socket_failure_while_waiting(self):
        self.select.select.side_effect = OSError('Network down')
        self.client.run()
        self.assertEqual(self.client.error_kind, 'network')
        self.assertEqual(self.client.status, 'Network down')

    def run_with_streams(self, inputs, outputs):
        # Keep board ACKs arriving every 250 ms, regardless of device health.
        checks = []
        for factory, readings in ((self.sd.InputStream, inputs), (self.sd.OutputStream, outputs)):
            stream = factory.return_value.__enter__.return_value
            probe = PropertyMock(side_effect=readings)
            type(stream).active = probe
            checks.append(probe)

        tick = 0

        def receive(*args):
            nonlocal tick
            tick += 1
            self.time.perf_counter.return_value = 1 + tick / 100
            if tick >= 175:
                self.client.stop()
            elif tick % 25 == 0:
                ack = struct.pack('<4sIIIII', b'VSA2', tick, 0, 0, 0, 0)
                self.sock.recv.side_effect = [ack, BlockingIOError()]
                return [self.sock], [], []
            return [], [], []

        self.select.select.side_effect = receive
        self.client.run()
        self.assertGreater(self.client.board_received, 0)
        self.sd.InputStream.return_value.__exit__.assert_called_once()
        self.sd.OutputStream.return_value.__exit__.assert_called_once()
        self.sock.close.assert_called_once()
        return [probe.call_count for probe in checks]

    def test_input_stops_despite_board_acks(self):
        checks = self.run_with_streams([False, False], [True, True])
        self.assertEqual((self.client.phase, self.client.error_kind), ('error', 'input'))
        self.assertEqual(checks[0], 2)
        self.assertIn('입력', self.client.status)
        set_language('en')
        self.assertIn('input', tr(self.client.status))

    def test_output_stops_despite_board_acks(self):
        self.run_with_streams([True, True], [False, False])
        self.assertEqual((self.client.phase, self.client.error_kind), ('error', 'output'))
        self.assertIn('출력', self.client.status)
        set_language('en')
        self.assertIn('output', tr(self.client.status))

    def test_transient_failures_are_independent_and_not_polled_every_packet(self):
        checks = self.run_with_streams([False, True, False], [True, OSError('busy'), True])
        self.assertEqual(checks, [3, 3])
        self.assertEqual((self.client.phase, self.client.error_kind), ('stopped', None))

    def test_device_query_failure_is_not_a_network_error(self):
        self.run_with_streams([True, True], [OSError('busy'), OSError('driver stopped')])
        self.assertEqual((self.client.phase, self.client.error_kind), ('error', 'output'))
        self.assertIn('driver stopped', self.client.status)

    def test_user_stop_during_second_check_is_not_device_failure(self):
        def active():
            if self.client.board_received >= 100:
                self.client.stop()
            return False

        checks = self.run_with_streams(active, [True, True])
        self.assertEqual(checks[0], 2)
        self.assertEqual((self.client.phase, self.client.error_kind), ('stopped', None))

    def test_input_format_and_output_stream_failures(self):
        self.endpoint_format.side_effect = ValueError('USB {1}')
        self.client.run()
        self.assertEqual(self.client.error_kind, 'input')
        self.assertEqual(self.client.status, 'USB {1}')
        self.sd.InputStream.assert_not_called()

        self.endpoint_format.side_effect = None
        self.sd.OutputStream.return_value.__enter__.side_effect = OSError('busy')
        retry = HeadsetClient('127.0.0.1', 1, 2)
        retry.run()
        self.assertEqual(retry.error_kind, 'output')
        self.assertEqual(retry.status, 'busy')
        self.sd.InputStream.return_value.__exit__.assert_called_once()

    def test_codec_init_error_does_not_open_devices(self):
        self.AACProcessor.side_effect = FileNotFoundError('ffmpeg')
        client = HeadsetClient('127.0.0.1', 1, 2, quality=QualitySettings('aac'))
        client.run()
        self.assertEqual(client.error_kind, 'quality')
        self.sd.InputStream.assert_not_called()


if __name__ == '__main__':
    unittest.main()
