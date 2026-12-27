"""PC audio endpoints <-> Wi-Fi ESP32 USB headset for phone calls."""
from contextlib import ExitStack
from i18n import Message, tr
import ipaddress
import queue
import secrets
import select
import socket
import struct
import threading
import time
import sys
import numpy as np
import sounddevice as sd
from protocol import LevelReader, ListeningLevel, ReturnBuffer, level_command, microphone
from audio_format import endpoint_format, PCMConverter
from audio_quality import QualitySettings, AACProcessor
from microphone_level import GainRamp


def _error_text(error):
    # Keep the source template for a live language switch. Preserve OS/device
    # errors verbatim, including error codes formatted by the driver.
    if len(error.args) == 1 and isinstance(error.args[0], Message):
        return error.args[0]
    return str(error)


class HeadsetClient:
    def __init__(self, host, input_device, output_device, buffer_ms=80, quality=None):
        ipaddress.IPv4Address(host)
        self.host, self.input_device, self.output_device = host, input_device, output_device
        self.session = secrets.randbelow(2**32 - 1) + 1
        self.returns = ReturnBuffer(self.session, buffer_ms)
        self.level = LevelReader(self.returns)   # plays the device's sound at the pace it arrives
        self.listening = ListeningLevel()        # the board's listening level, linked with the phone's volume
        self.captured = queue.Queue(maxsize=20)
        self.quality = quality or QualitySettings()
        self.outbound = queue.Queue(maxsize=20) if self.quality.mode == 'aac' else self.captured
        self.quality_thread = self.processor = None
        self.quality_error = None
        self.quality_drops = self.send_underruns = 0
        self.quality_report = {}
        self.stop_event = threading.Event()
        self.thread = None
        self.input_gain = self.output_gain = 1.0
        self.microphone_ramp = GainRamp()
        self.input_clipped_samples = 0
        self.mic_peaks = None  # UI attaches a bounded deque only while the meter is visible.
        self.mic_muted = self.return_muted = False
        self.phase = 'starting'
        self.error_kind = None
        self.status = tr('연결 준비 중')
        self.sent = self.audio_errors = 0
        self.last_capture = None
        self.capture_overflow_drops = self.capture_expired_drops = self.send_stale_drops = 0
        self.send_pressure_drops = self.socket_blocked_drops = 0
        self.capture_errors = self.playback_errors = 0
        self.board_received = self.board_underruns = self.board_return_drops = 0
        self.input_rate = self.output_rate = 48000
        self.capture_converter = PCMConverter(48000, 48000)
        self.playback_converter = PCMConverter(48000, 48000)

    def start(self):
        self.thread = threading.Thread(target=self.run, name='ESP32-headset', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    @property
    def input_drops(self):
        # Retain the original total without two threads updating the same counter.
        return (self.capture_overflow_drops + self.capture_expired_drops + self.send_stale_drops +
                self.send_pressure_drops + self.socket_blocked_drops)

    def capture(self, data, frames, timing, status):
        if status: self.audio_errors += 1; self.capture_errors += 1
        now = time.perf_counter()
        if self.last_capture is not None and now - self.last_capture > .3:
            # The callback may resume before the sender after a PC suspension.
            # Clear the old microphone tail before publishing any fresh block.
            self.capture_converter.clear()
            peaks = self.mic_peaks
            if peaks is not None:
                peaks.clear()
            for _ in range(self.captured.qsize()):
                try: self.captured.get_nowait()
                except queue.Empty: break
                self.capture_expired_drops += 1
        self.last_capture = now
        mono = data.astype(np.int32).mean(axis=1)
        mono = self.microphone_ramp.apply(mono, self.input_gain, self.input_rate)
        clipped = int(np.count_nonzero((mono < -32768) | (mono > 32767)))
        self.input_clipped_samples += clipped
        peaks = self.mic_peaks
        if peaks is not None and not self.mic_muted and mono.size:
            # Publish only a level, never a reference to the audio or a Tk widget.
            peak = float(np.abs(mono).max())
            # -32768 is valid PCM16, +32768 is already clipped.
            peaks.append(max(32769.0, peak) if clipped else peak)
        self.capture_converter.push(mono)
        while True:
            block = self.capture_converter.pop(480)
            if block is None: break
            pcm = bytes(960) if self.mic_muted else block.tobytes()
            try: self.captured.put_nowait(pcm)
            except queue.Full:
                try:
                    self.captured.get_nowait()
                except queue.Empty:
                    pass  # The sender already drained it.
                else:
                    self.capture_overflow_drops += 1
                # This callback is the only producer of captured audio.
                self.captured.put_nowait(pcm)

    def playback(self, data, frames, timing, status):
        if status: self.audio_errors += 1; self.playback_errors += 1
        data.fill(0)
        # A resampler can still hold audio after the return stream expired,
        # even if we don't need another network packet in this callback.
        if self.playback_converter.resampler is not None or len(self.playback_converter.pending):
            if self.returns.check_expiry() != self.level.generation:
                self.playback_converter.clear()
        mono = self.playback_converter.pop(frames)
        while mono is None:
            pcm = self.level.read()
            self.playback_converter.push(np.frombuffer(pcm, dtype='<i2'))
            mono = self.playback_converter.pop(frames)
        if not self.return_muted:
            # Firmware that reports a listening level applies it itself; older firmware, the app's slider here.
            mono = mono.astype(np.float32) * (1.0 if self.listening.linked else self.output_gain)
            data[:] = np.clip(mono, -32768, 32767).astype(np.int16)[:, None]

    def encode_audio(self):
        try:
            while not self.stop_event.is_set():
                try: pcm = self.captured.get(timeout=.05)
                except queue.Empty: continue
                for block in self.processor.push(pcm):
                    if self.stop_event.is_set(): break
                    try: self.outbound.put_nowait(block)
                    except queue.Full:
                        try: self.outbound.get_nowait()
                        except queue.Empty: pass
                        try: self.outbound.put_nowait(block)
                        except queue.Full: pass
                        self.quality_drops += 1
                self.quality_report = self.processor.report()
        except Exception as error:
            self.quality_error = tr('AAC 처리 실패: {v0}', v0=_error_text(error))
            self.stop_event.set()

    def run(self):
        timer = None; sock = None; seq = 0; com_initialized = False
        # Classify failures at the operation that failed, independently of
        # the current UI language and the driver's localized error text.
        stage = 'other'
        try:
            if sys.platform == 'win32':
                import ctypes
                # WASAPI activation is per-thread: initializing PortAudio in
                # the GUI thread does not initialize this audio worker's COM.
                result = ctypes.windll.ole32.CoInitializeEx(None, 0)
                if result not in (0, 1):
                    raise RuntimeError(tr('Windows 오디오 초기화 실패: 0x{v0:08X}', v0=result & 4294967295))
                com_initialized = True
                timer = ctypes.windll.winmm; timer.timeBeginPeriod(1)
            stage = 'network'
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect((self.host, 49152)); sock.setblocking(False)
            stage = 'input'
            self.input_rate, input_channels = endpoint_format(self.input_device, 'input')
            stage = 'output'
            self.output_rate, output_channels = endpoint_format(self.output_device, 'output')
            stage = 'input'
            self.capture_converter = PCMConverter(self.input_rate, 48000)
            self.microphone_ramp = GainRamp(self.input_gain)
            stage = 'output'
            self.playback_converter = PCMConverter(48000, self.output_rate)
            if self.quality.mode == 'aac':
                stage = 'quality'
                self.processor = AACProcessor(self.quality)
                self.quality_thread = threading.Thread(target=self.encode_audio, name='AAC-quality', daemon=True)
                self.quality_thread.start()
            with ExitStack() as streams:
                stage = 'input'
                mic = streams.enter_context(sd.InputStream(
                    device=self.input_device, samplerate=self.input_rate, channels=input_channels,
                    dtype='int16', blocksize=round(self.input_rate / 100), callback=self.capture))
                stage = 'output'
                headphones = streams.enter_context(sd.OutputStream(
                    device=self.output_device, samplerate=self.output_rate, channels=output_channels,
                    dtype='int16', blocksize=round(self.output_rate / 100), callback=self.playback))
                stage = 'other'
                # On Windows with Python 3.10/3.11, monotonic() can tick only
                # every 15.625 ms. Use the high-resolution clock for 10 ms audio.
                started = next_send = time.perf_counter(); last_ack = 0
                endpoints = (('input', mic), ('output', headphones))
                inactive = set()
                next_stream_check = started + .5
                instant_capture = self.input_rate == 48000 and self.quality.mode == 'pcm'
                capture_ready = instant_capture
                prime_blocks = self.quality.prime_blocks if self.quality.mode == 'aac' else 4
                reserve = 2 if instant_capture else prime_blocks
                deadline = next_send
                full_ticks = 0
                recovering = False
                self.phase, self.status = 'waiting', tr('보드 응답 대기')
                while not self.stop_event.is_set():
                    now = time.perf_counter()
                    if now >= next_send:
                        depth = self.outbound.qsize()
                        if now > deadline + .03:
                            # Skip at most the missed slots, preserving the codec/resampler reserve.
                            missed = int((now - deadline) * 100)
                            expired = self.last_capture is not None and now - self.last_capture > .3
                            skip = depth if expired else min(missed, max(0, depth - reserve))
                            for _ in range(skip):
                                try: self.outbound.get_nowait()
                                except queue.Empty: break
                                self.send_stale_drops += 1
                            if expired:
                                capture_ready = instant_capture
                            deadline = now
                            full_ticks = 0
                            recovering = False
                        else:
                            # A full startup queue can stay full indefinitely. Ignore isolated
                            # batches, then trim slowly until two spare blocks above priming.
                            if depth <= reserve + 2:
                                recovering = False
                            high = depth >= self.outbound.maxsize - 2
                            full_ticks = full_ticks + 1 if high or recovering else 0
                            if full_ticks >= (50 if recovering else 10):
                                try:
                                    self.outbound.get_nowait()
                                except queue.Empty:  # Capture already flushed the expired queue.
                                    recovering = False
                                else:
                                    self.send_pressure_drops += 1
                                    recovering = True
                                full_ticks = 0
                        # Prime across the resampler's variable output batches.
                        if not capture_ready and self.outbound.qsize() >= prime_blocks:
                            capture_ready = True
                        try: pcm = self.outbound.get_nowait() if capture_ready else bytes(960)
                        except queue.Empty:
                            pcm = bytes(960); self.send_underruns += 1; capture_ready = instant_capture
                        # Mute must take effect even with AAC frames already queued.
                        if self.mic_muted: pcm = bytes(960)
                        try: sock.send(microphone(self.session, seq, pcm)); self.sent += 1
                        except BlockingIOError:
                            self.socket_blocked_drops += 1
                        seq = (seq + 1) & 0xffffffff
                        # Retain the 10 ms clock, but spread short catch-up runs over time.
                        deadline += .01
                        next_send = max(deadline, now + .005)
                        # The volume control shares its time base with the UI.
                        level = self.listening.due(time.monotonic())
                        if level:
                            try: sock.send(level_command(self.session, level[1], level[0]))
                            except BlockingIOError: pass
                    # ACKs can continue after a local stream stops. Check before
                    # calculating the wait for the next packet, outside both
                    # callbacks. Tolerate one failed check in each direction.
                    if now >= next_stream_check:
                        next_stream_check = now + .5
                        for direction, stream in endpoints:
                            if self.stop_event.is_set():
                                break
                            try:
                                running = stream.active
                            except Exception as error:
                                reason = _error_text(error)
                            else:
                                if running:
                                    inactive.discard(direction)
                                    continue
                                reason = (tr('오디오 입력이 중단되었습니다.') if direction == 'input'
                                          else tr('오디오 출력이 중단되었습니다.'))
                            if direction in inactive and not self.stop_event.is_set():
                                stage = direction
                                raise RuntimeError(reason)
                            inactive.add(direction)
                        if self.stop_event.is_set():
                            break
                    readable, _, _ = select.select([sock], [], [], max(0, min(.01, next_send-time.perf_counter())))
                    if readable:
                        for _ in range(32):
                            try: data = sock.recv(2048)
                            except BlockingIOError: break
                            if len(data) == 24 and data[:4] == b'VSA2':
                                _, self.board_received, self.board_underruns, _, _, self.board_return_drops = struct.unpack('<4sIIIII', data)
                                last_ack = time.perf_counter()
                                self.phase, self.status = 'connected', tr('양방향 연결됨 · 기기 소리는 선택한 출력으로 재생')
                            elif not self.listening.state(data): self.returns.push(data)
                    if now - max(started, last_ack) > 8:
                        stage = 'timeout'
                        raise RuntimeError(tr('보드 응답 없음: IP·같은 네트워크·양방향 펌웨어를 확인하세요.'))
                    if last_ack and now-last_ack>2:
                        self.phase, self.status = 'delayed', tr('보드 응답이 지연되고 있어요.')
                if self.quality_error:
                    stage = 'quality'
                    raise RuntimeError(self.quality_error)
                self.phase, self.status = 'stopped', tr('연결 종료 · USB 마이크는 무음')
        except Exception as error:
            if stage == 'other' and self.phase in ('waiting', 'connected', 'delayed') and isinstance(error, OSError):
                stage = 'network'
            self.error_kind = stage
            self.phase, self.status = 'error', _error_text(error)
        finally:
            self.stop_event.set()
            if self.quality_thread: self.quality_thread.join(timeout=2)
            if self.processor: self.processor.close()  # ends the FFmpeg child processes
            if sock:
                try: sock.send(microphone(self.session, seq, b'', stop=True))
                except OSError: pass
                sock.close()
            if timer: timer.timeEndPeriod(1)
            if com_initialized: ctypes.windll.ole32.CoUninitialize()
