"""Exercise the real connection loop with a simulated clock, audio and UDP."""
import struct
import unittest
from unittest.mock import patch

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
        self.time.monotonic.return_value = 1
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
                self.time.monotonic.return_value += 2.1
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
            self.time.monotonic.return_value += 8.1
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
