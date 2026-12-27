"""Replay deterministic packet arrivals through the 48 kHz PC playback callback.

python -B tools/stress_playback.py --source build/buffer-check/baseline --output before.json
python -B tools/stress_playback.py --output after.json

No real clock pacing, driver, network, device or application startup. Each
invocation imports one source tree in a fresh process. Use the same arguments
and interpreter for comparisons. Times describe simulated playout only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
TICK_US = 10_000
MARKERS = (15, 30, 45, 60, 75)
SEED = 2301


def arrivals(case, buffer_ms, ticks, drift_pct):
    """Return an ordered list of (arrival microseconds, sequence number)."""
    rng = random.Random(SEED)
    events = []
    seq = 0
    while True:
        # The first arrival is 1 ms after playback starts. Steady playback
        # therefore begins at tick 4 / 8 / 12, according to the selected buffer.
        at = 1000 + seq * TICK_US * 100 // (100 + drift_pct)
        if at >= ticks * TICK_US:
            break
        if case == 'jitter' and seq >= 12:
            at += rng.randrange(34_001)
        elif case == 'reorder' and seq in MARKERS:
            at = seq * TICK_US + buffer_ms * 1000 - 5000
        elif case == 'burst' and 15 <= seq % 30 < 21:
            at += (21 - seq % 30) * TICK_US
        if case == 'duplicate' and seq in MARKERS:
            events.append((at + 2000, seq))
        if case != 'loss' or seq not in MARKERS:
            events.append((at, seq))
        seq += 1
    return sorted(events)


def distribution(values):
    ordered = sorted(values)
    return {f'p{p}': round(ordered[(len(values) * p - 1) // 100], 3)
            for p in (50, 95)} | {'min': round(ordered[0], 3), 'max': round(ordered[-1], 3)}


def replay(protocol, client, signal, case, buffer_ms, ticks, drift_pct=0):
    import numpy as np

    events = arrivals(case, buffer_ms, ticks, drift_pct)
    # Only this process's protocol module uses the virtual clock. The real
    # playback callback calls LevelReader.read() without a timestamp.
    protocol.time = types.SimpleNamespace(monotonic=lambda: now / 1e6)
    buf = client.returns
    out = np.empty((protocol.FRAMES, 2), dtype='<i2')
    zero = bytes(protocol.PCM_BYTES)
    previous = None
    digest = hashlib.sha256()
    queued, buffered = [], []
    first = None
    event = repeats = silent = partial = consecutive = longest = mismatches = 0
    for tick in range(ticks):
        now = tick * TICK_US
        while event < len(events) and events[event][0] <= now:
            at, seq = events[event]
            header = protocol.HEADER.pack(b'VSR1', client.session, seq, protocol.FRAMES, 0)
            buf.push(header + signal[seq % len(signal)], now=at / 1e6)
            event += 1
        client.playback(out, protocol.FRAMES, None, None)
        pcm = out[:, 0].tobytes()
        digest.update(pcm)
        if first is None:
            if pcm == zero:
                continue
            first = tick
        silent += pcm == zero
        # Clock compensation may split a missing packet across two callbacks.
        # Count non-silent blocks containing at least 1 ms of contiguous zeros.
        if pcm != zero and bytes(96) in pcm:
            bounds = np.r_[-1, np.flatnonzero(out[:, 0]), protocol.FRAMES]
            partial += int(np.diff(bounds).max() > 48)
        consecutive = consecutive + 1 if pcm == zero else 0
        longest = max(longest, consecutive)
        repeats += pcm != zero and pcm == previous
        previous = pcm
        # For the one-second fixtures the clock adjustment has not kicked in.
        # Compare each audible slot with the exact source samples, including
        # the intentionally missing packets in the loss fixture.
        if not drift_pct and case != 'burst':
            seq = tick - buffer_ms // 10
            expected = zero if case == 'loss' and seq in MARKERS else signal[seq % len(signal)]
            mismatches += pcm != expected
        queued.append(buf.queued_ms)
        buffered.append(buf.queued_ms + len(client.level.pending) / 48)
    if first is None:
        raise RuntimeError(f'No audio for {case} at {buffer_ms} ms')
    return {
        'case': case, 'buffer_ms': buffer_ms, 'clock_drift_pct': drift_pct,
        'duration_s': ticks / 100, 'first_audio_ms': first * 10,
        'silent_blocks_after_start': silent, 'longest_silence_after_start_ms': longest * 10,
        'partial_silence_blocks_1ms_or_more': partial,
        'consecutive_nonzero_repeats': repeats,
        'pcm_mismatch_blocks': None if drift_pct or case == 'burst' else mismatches,
        'arrivals': event, 'accepted': buf.received, 'reordered': buf.reordered,
        'lost': buf.lost, 'late': buf.late, 'underruns': buf.underruns, 'discarded': buf.discarded,
        'queued_ms': distribution(queued), 'queued_including_reader_ms': distribution(buffered),
        'final_rate_ppm': round(client.level.rate_ppm), 'mono_sha256': digest.hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT, help='Directory with client.py and protocol.py')
    parser.add_argument('--output', type=Path, help='Write JSON here instead of stdout')
    parser.add_argument('--drift-seconds', type=int, default=120)
    args = parser.parse_args()
    source = args.source.resolve()
    if not all((source / file).is_file() for file in ('protocol.py', 'client.py')):
        parser.error('--source must contain both protocol.py and client.py')
    if args.drift_seconds < 1:
        parser.error('--drift-seconds must be positive')
    os.environ['OPENBLAS_NUM_THREADS'] = '1'
    sys.path[:0] = [str(source), str(ROOT)]
    sys.modules['sounddevice'] = types.ModuleType('sounddevice')
    import numpy as np
    import protocol
    from client import HeadsetClient

    # Non-silent, distinct blocks let us detect repeats and reordering by bytes.
    rng = np.random.default_rng(SEED)
    signal = [x.tobytes() for x in rng.integers(-8192, 8192, (256, protocol.FRAMES), dtype='<i2')]
    cases = [(name, 100, 0) for name in ('normal', 'jitter', 'reorder', 'duplicate', 'burst', 'loss')]
    cases += [('drift', args.drift_seconds * 100, pct) for pct in (-2, -1, 1, 2)]
    rows = []
    for buffer_ms in (40, 80, 120):
        for case, ticks, drift in cases:
            client = HeadsetClient('127.0.0.1', None, None, buffer_ms)
            rows.append(replay(protocol, client, signal, case, buffer_ms, ticks, drift))
    report = {
        'source': str(source), 'seed': SEED, 'sample_rate_hz': 48000, 'block_ms': 10,
        'scope': 'Virtual time, stereo playback, no hardware, network, GUI or AAC.',
        'fixtures': {
            'normal': '1 ms arrival delay', 'jitter': '1-35 ms delay after the first 12 blocks',
            'reorder': 'Five packets arrive 5 ms before their playout slots',
            'duplicate': 'Five extra copies arrive 2 ms after the originals',
            'burst': 'Three bursts hold six packets each for up to 60 ms',
            'loss': 'Five packets omitted entirely', 'drift': 'Sender clock offset relative to playout',
        },
        'notes': 'Queue ranges sampled after callbacks from first audio. Reader-inclusive values '
                 'include prefetched PCM. Longest silence counts full 10 ms blocks only. '
                 'Mismatch counts compare fixed playout slots, excluding expected loss silence. '
                 'Burst and drift can shift slots, so exact matching is disabled for them.',
        'results': rows,
    }
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + '\n', encoding='utf-8')
    else:
        print(text)


if __name__ == '__main__':
    main()
