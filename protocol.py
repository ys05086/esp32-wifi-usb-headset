"""ESP32 Wi-Fi headset duplex-v1: 48 kHz mono PCM16LE, 480 frames per UDP packet."""
import secrets
import struct
import threading
import time

import numpy as np

FRAMES = 480
PCM_BYTES = 960
HEADER = struct.Struct('<4sIIHH')


def microphone(session, sequence, pcm, stop=False):
    if not session or (len(pcm) != (0 if stop else PCM_BYTES)):
        raise ValueError('Invalid microphone packet')
    return HEADER.pack(b'VSM1', session, sequence, 0 if stop else FRAMES, 1 if stop else 2) + pcm


# The listening level the board applies to the device's sound (firmware with it reports it; older firmware
# does not, and an older app ignores the report). Levels are in 1/256 dB, SILENT for silence.
LEVEL_COMMAND = struct.Struct('<4sIhHI')   # VSL1, session, level, 0, command id
LEVEL_STATE = struct.Struct('<4shHII')     # VSV1, level, flags (1: set by the PC, 2: the phone sets one), changes, command
SILENT = -32768


def level_command(session, db, command):
    """VSL1: the PC sets the board's listening level (dB, None for silence)."""
    raw = SILENT if db is None else max(-32767, min(0, round(db * 256)))
    return LEVEL_COMMAND.pack(b'VSL1', session, raw, 0, command)


def slider_db(position):
    """The listening slider: 0 is silence, 100 is 0 dB, 2 positions a dB."""
    return None if position <= 0 else (min(position, 100) - 100) / 2


def slider_position(db):
    return 0.0 if db is None else max(0.0, min(100.0, 100 + 2 * db))


class ListeningLevel:
    """The board's listening level as the PC app sees and sets it: the phone's volume, or the PC's when the PC
    changed it last. The board applies it, so once it reports one the app plays at unity. set() asks for a
    level; the command goes out now and again every RESEND until the board echoes it, for at most GIVE_UP.
    The UI thread calls set(); the network thread state() and due().
    """
    RESEND = .1
    GIVE_UP = 3.0

    def __init__(self):
        self.lock = threading.Lock()
        self.linked = False       # the board reports a level and applies it
        self.db = 0.0             # the board's level; None: silent
        self.by_pc = self.phone_sets = False
        self.changes = None
        # A fresh id each connection: the board ignores a repeat of the last one it took.
        self.command = secrets.randbelow(2**32)
        self.wanted = None        # (command, dB) the board has yet to echo
        self.asked_at = self.sent_at = 0.0

    def state(self, data):
        """Takes a VSV1 report; False for any other packet."""
        if len(data) != LEVEL_STATE.size or data[:4] != b'VSV1':
            return False
        _, raw, flags, changes, command = LEVEL_STATE.unpack(data)
        with self.lock:
            self.db = None if raw == SILENT else raw / 256
            self.by_pc, self.phone_sets = bool(flags & 1), bool(flags & 2)
            self.changes, self.linked = changes, True
            if self.wanted and command == self.wanted[0]:
                self.wanted = None
        return True

    def set(self, db, now=None):
        with self.lock:
            self.command = (self.command + 1) & 0xffffffff
            self.wanted = (self.command, db)
            self.asked_at, self.sent_at = time.monotonic() if now is None else now, 0.0

    def due(self, now):
        """The (command, dB) to send now, if any."""
        with self.lock:
            if not self.wanted:
                return None
            if now - self.asked_at > self.GIVE_UP:
                self.wanted = None
                return None
            if now - self.sent_at < self.RESEND:
                return None
            self.sent_at = now
            return self.wanted

    @property
    def pending(self):
        return self.wanted is not None


class LevelReader:
    """Plays a ReturnBuffer at the pace the device actually sends, as the board does for its microphone.

    A USB host that sends 1% fewer packets (an iPhone did: 982 a second) empties a fixed buffer once a second,
    10 ms of silence each time. Once a second this measures the device's surplus from the buffer's mean level,
    then reads that many frames more or fewer than it plays (plus feedback when the queue is outside
    its normal range), at most MAX_ADJUST per 480 (2.5%), by linear interpolation. With no
    drift it is a plain copy. Only the audio callback calls read().
    """
    MAX_ADJUST = 12
    WINDOW = 100      # reads per decision, ~1 s

    def __init__(self, returns):
        self.returns = returns
        self.target = returns.target_blocks * FRAMES * 3 // 4
        self.removed = self.added = 0
        self._restart()

    def _restart(self):
        self.generation = self.returns.generation
        self.pending = np.empty(0, np.int16)
        self.rate = 0.0
        self.reads, self.window_min, self.window_sum, self.last_mean, self.adjust = 0, None, 0, None, 0

    @property
    def rate_ppm(self):
        return self.rate * 1e6 / 48000

    def read(self, now=None):
        if len(self.pending) >= FRAMES - self.MAX_ADJUST:
            # Even a callback fully supplied by the reader must observe expiry.
            self.returns.check_expiry(now)
        if not self.returns.primed or self.generation != self.returns.generation:
            self._restart()
            return self.returns.read(now)
        take = FRAMES + self.adjust
        # Only stretching needs a sample beyond the consumed range. Pulling
        # that packet on a plain copy declares it lost one callback too soon.
        if take == FRAMES and not len(self.pending):
            pcm = self.returns.read(now)
        else:
            needed = take + (take < FRAMES)
            while len(self.pending) < needed:
                block = self.returns.read(now)
                if self.generation != self.returns.generation:
                    self._restart()
                    return block
                self.pending = np.concatenate((self.pending, np.frombuffer(block, '<i2')))
            if take == FRAMES:
                pcm = self.pending[:FRAMES].astype('<i2', copy=False).tobytes()
            else:
                where = np.arange(FRAMES) * (take / FRAMES)
                out = np.interp(where, np.arange(needed), self.pending[:needed])
                pcm = np.round(out).astype('<i2').tobytes()
                if take > FRAMES: self.removed += take - FRAMES
                else: self.added += FRAMES - take
            self.pending = self.pending[take:]
        level = self.returns.queued_frames + len(self.pending)
        self.window_min = level if self.window_min is None else min(self.window_min, level)
        self.window_sum += level
        self.reads += 1
        if self.reads == self.WINDOW // 2:
            self.first_half = self.window_sum
        if self.reads == self.WINDOW:
            mean = self.window_sum / self.WINDOW
            upper = (self.returns.target_blocks - 1) * FRAMES
            if self.last_mean is not None:
                self.rate += ((mean - self.last_mean) + self.adjust * self.WINDOW - self.rate) / 4
            elif self.window_min <= FRAMES or mean > upper + FRAMES / 2:
                # At 40 ms and -2% the queue can empty before a second
                # full window. Estimate the initial trend from two half-windows.
                initial = (self.window_sum - 2 * self.first_half) * 4 / self.WINDOW
                limit = self.MAX_ADJUST * self.WINDOW
                self.rate = max(-limit, min(limit, initial))
            self.last_mean = mean
            # A punctual stream has target_blocks - 1 packets after each read.
            # Do not resample it just to drain a healthy one- or two-block margin.
            stable = mean == self.window_min and self.target <= mean <= upper
            error = 0 if stable else self.window_min - self.target
            want = self.rate + error / 4
            self.adjust = int(max(-self.MAX_ADJUST, min(self.MAX_ADJUST, round(want / self.WINDOW))))
            self.reads, self.window_min, self.window_sum = 0, None, 0
        return pcm


class ReturnBuffer:
    MAX_BLOCKS = 20

    def __init__(self, session, buffer_ms=80):
        self.session = session
        self.lock = threading.Lock()
        self.blocks = {}
        self.target_blocks = max(4, min(12, int(buffer_ms) // 10))
        self.next_sequence = None
        self.last_received = None
        self.generation = 0
        self.starting = True
        self.primed = False
        self.received = self.lost = self.underruns = self.discarded = 0
        self.reordered = self.late = self.duplicates = 0
        self.max_gap_ms = 0.0
        self.highest_sequence = None
        self.starved_reads = 0

    @property
    def queued_ms(self):
        with self.lock: return len(self.blocks) * 10

    @property
    def queued_frames(self):
        with self.lock: return len(self.blocks) * FRAMES

    def _expire(self, now):
        if self.next_sequence is not None and now - self.last_received > .3:
            self.discarded += len(self.blocks)
            self.blocks.clear()
            self.primed = False
            self.starting = True
            self.next_sequence = self.highest_sequence = None
            self.starved_reads = 0
            self.generation += 1

    def check_expiry(self, now=None):
        """A resampled endpoint can play from its own FIFO without calling read()."""
        with self.lock:
            self._expire(time.monotonic() if now is None else now)
            return self.generation

    def push(self, data, now=None):
        now = time.monotonic() if now is None else now
        if len(data) != 976:
            return False
        magic, session, seq, frames, flags = HEADER.unpack_from(data)
        if (magic, session, frames, flags) != (b'VSR1', self.session, FRAMES, 0):
            return False
        with self.lock:
            self._expire(now)
            if seq in self.blocks:
                self.duplicates += 1
                return False
            if self.next_sequence is None: self.next_sequence = seq
            gap = (seq - self.next_sequence) & 0xffffffff
            if gap >= 0x80000000:
                # Before the first read, even the first two arrivals may be reversed.
                if not self.starting or ((self.highest_sequence - seq) & 0xffffffff) >= self.target_blocks:
                    self.late += 1
                    return False
                self.next_sequence = seq
            elif gap >= self.MAX_BLOCKS:
                # A stalled consumer may already have a complete, recent
                # buffer. Keep that contiguous tail across sequence wrap.
                first, recent = seq, {}
                for _ in range(self.target_blocks - 1):
                    previous = (first - 1) & 0xffffffff
                    if previous not in self.blocks:
                        break
                    recent[previous] = self.blocks[previous]
                    first = previous
                self.discarded += len(self.blocks) - len(recent)
                self.blocks = recent
                self.next_sequence = first
                self.primed = self.starting = False
                self.starved_reads = 0
                self.generation += 1
            if self.highest_sequence is not None and ((seq-self.highest_sequence) & 0xffffffff) >= 0x80000000:
                self.reordered += 1
            else: self.highest_sequence = seq
            if self.last_received is not None:
                self.max_gap_ms = max(self.max_gap_ms, (now-self.last_received)*1000)
            self.blocks[seq] = data[16:]
            self.last_received = now; self.received += 1
        return True

    def read(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            self._expire(now)
            if not self.primed:
                if len(self.blocks) < self.target_blocks:
                    return bytes(PCM_BYTES)
                if self.starved_reads >= 3:
                    # A sustained outage has already played silence. Do not
                    # play the same gap again once fresh audio is buffered.
                    skipped = min((seq - self.next_sequence) & 0xffffffff for seq in self.blocks)
                    self.lost += skipped
                    self.next_sequence = (self.next_sequence + skipped) & 0xffffffff
                self.primed = True
                self.starting = False
            pcm = self.blocks.pop(self.next_sequence, None)
            if pcm is not None:
                self.next_sequence = (self.next_sequence + 1) & 0xffffffff
                self.starved_reads = 0
                return pcm
            if self.blocks:
                # Only declare loss at its playback deadline. A later packet
                # arriving first no longer destroys the opportunity to reorder.
                self.lost += 1
                self.next_sequence = (self.next_sequence + 1) & 0xffffffff
            if not self.starved_reads: self.underruns += 1
            self.starved_reads += 1
            # A single late block need not cause another full buffer wait.
            # Sustained starvation re-primes instead of endlessly playing gaps.
            if self.starved_reads >= 3: self.primed = False
            return bytes(PCM_BYTES)
