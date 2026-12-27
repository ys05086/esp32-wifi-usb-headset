"""Compare PCM callbacks offline. Run with python -B tools/benchmark_audio.py.

Each child imports NumPy only after its OpenBLAS environment has been set.
The callbacks run sequentially, without pacing, audio drivers, sockets or the GUI.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import time
import types

ROOT = Path(__file__).resolve().parent.parent
WARMUP = 100
BLOCKS = 1000
CASES = ((48000, 1), (48000, 3), (44100, 3), (96000, 3))


def timings(ns):
    ordered = sorted(ns)
    elapsed_ms = sum(ns) / 1e6
    return {
        **{f'p{p}_ms': round(ordered[(len(ns) * p - 1) // 100] / 1e6, 5) for p in (50, 95, 99)},
        'max_ms': round(ordered[-1] / 1e6, 5),
        'over_10ms': sum(n > 10_000_000 for n in ns),
        'total_ms': round(elapsed_ms, 3),
        'ms_per_audio_second': round(elapsed_ms / (len(ns) * 0.01), 3),
    }


def run_case(rate, gain):
    import numpy as np
    from audio_format import PCMConverter
    from client import HeadsetClient
    from microphone_level import GainRamp
    from protocol import FRAMES, HEADER

    client = HeadsetClient('127.0.0.1', None, None)
    client.input_rate = client.output_rate = rate
    client.input_gain, client.output_gain = gain, 0.8
    client.microphone_ramp = GainRamp(gain)
    client.capture_converter = PCMConverter(rate, 48000)
    client.playback_converter = PCMConverter(48000, rate)
    frames = rate // 100
    rng = np.random.default_rng(20261227)
    # One fixed synthetic return signal for every case, stereo input per rate.
    returns = [block.tobytes() for block in rng.integers(-14000, 14000, (32, FRAMES), dtype='<i2')]
    inputs = rng.integers(-14000, 14000, (32, frames, 2), dtype='<i2')
    output = np.empty_like(inputs[0])
    sent, played = hashlib.sha256(), hashlib.sha256()
    capture_ns, playback_ns = [], []
    captured_bytes = played_bytes = 0

    def push_packet(seq):
        header = HEADER.pack(b'VSR1', client.session, seq, FRAMES, 0)
        if not client.returns.push(header + returns[seq % len(returns)]):
            raise RuntimeError('Synthetic return packet rejected')

    prefill = client.returns.target_blocks - 1
    for i in range(prefill):
        push_packet(i)
    for i in range(WARMUP + BLOCKS):
        push_packet(prefill + i)
        data = inputs[i % len(inputs)]
        start = time.perf_counter_ns()
        client.capture(data, frames, None, None)
        middle = time.perf_counter_ns()
        client.playback(output, frames, None, None)
        end = time.perf_counter_ns()
        if i >= WARMUP:
            capture_ns.append(middle - start)
            playback_ns.append(end - middle)
        # Include startup in the byte check. HQ resampling may emit zero or
        # several blocks per callback. Do not time the simulated consumer.
        while True:
            try:
                pcm = client.captured.get_nowait()
            except queue.Empty:
                break
            sent.update(pcm)
            captured_bytes += len(pcm)
        played.update(output)
        played_bytes += output.nbytes

    if not captured_bytes or client.input_drops or client.returns.underruns or client.returns.lost:
        raise RuntimeError('Incomplete synthetic audio stream')
    return {
        'rate_hz': rate, 'mic_gain_percent': gain * 100,
        'capture': timings(capture_ns), 'playback': timings(playback_ns),
        'pair': timings([a + b for a, b in zip(capture_ns, playback_ns)]),
        'pcm': {'capture_bytes': captured_bytes, 'capture_sha256': sent.hexdigest(),
                'playback_bytes': played_bytes, 'playback_sha256': played.hexdigest(),
                'clipped_input_samples': client.input_clipped_samples},
    }


def worker():
    sys.path.insert(0, str(ROOT))
    sys.modules['sounddevice'] = types.ModuleType('sounddevice')
    import numpy
    import soxr
    return {'OPENBLAS_NUM_THREADS': os.environ.get('OPENBLAS_NUM_THREADS'),
            'python': sys.version.split()[0], 'numpy': numpy.__version__, 'soxr': soxr.__version__,
            'cases': [run_case(*case) for case in CASES]}


def compare():
    variants = {}
    for name in ('unset', 'single'):
        env = os.environ.copy()
        env.pop('OPENBLAS_NUM_THREADS', None)
        if name == 'single':
            env['OPENBLAS_NUM_THREADS'] = '1'
        command = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--worker']
        variants[name] = json.loads(subprocess.check_output(
            command, env=env, timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
    matches = [a['pcm'] == b['pcm'] for a, b in zip(variants['unset']['cases'], variants['single']['cases'])]
    return {
        'scope': 'Unpaced, sequential PCM callbacks only. No hardware, network, GUI or AAC. '
                 'Wall times do not measure end-to-end latency or live CPU usage.',
        'block_ms': 10, 'warmup_pairs': WARMUP, 'measured_pairs': BLOCKS,
        'measured_audio_seconds_per_case': BLOCKS * 0.01, 'digests_include_warmup': True,
        'pcm_matches_by_case': matches, 'all_pcm_match': all(matches), **variants,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--output', type=Path, default=ROOT / 'build/ui-memory/audio-compare.json')
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker()))
    else:
        result = compare()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        print(args.output, 'PCM match:', result['all_pcm_match'])
        sys.exit(0 if result['all_pcm_match'] else 1)
