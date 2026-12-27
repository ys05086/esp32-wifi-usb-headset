"""Device choices and session data shared by the display and JSON export."""
from i18n import tr


def device_choices(devices, apis):
    """Keep every host API selectable and prefer WASAPI on first use."""
    names = [apis[d['hostapi']]['name'] for d in devices]
    order = sorted(range(len(devices)), key=lambda i: names[i] != 'Windows WASAPI')

    def choices(direction):
        return {f"{devices[i]['name']} · {names[i]} · {i}": i
                for i in order if devices[i][f'max_{direction}_channels']}

    return choices('input'), choices('output')


def device_key(label):
    # Only the numeric PortAudio index can change across restarts.
    return label.rsplit(' · ', 1)[0]


def select_device(choices, current, saved):
    if current in choices:
        return current
    key = device_key(current) if current else saved
    if not key:
        return next(iter(choices), '')
    # Never silently substitute a different microphone for a missing one.
    return next((label for label in choices if device_key(label) == key), '')


def select_output(choices, current, saved, was_duplicate=False):
    """Never choose a virtual cable just because it came first in enumeration."""
    if current in choices:
        return current
    key = device_key(current) if current else saved
    if not key:
        return next(iter(choices)) if len(choices) == 1 else ''
    # Duplicate names cannot be resolved safely by a transient PortAudio
    # number after a restart or unplug. Require another deliberate choice.
    matches = [name for name in choices if device_key(name) == key]
    return matches[0] if len(matches) == 1 and not was_duplicate else ''


def duplicate_output(choices, label):
    key = device_key(label)
    return sum(device_key(name) == key for name in choices) > 1


def recovery_hint(kind):
    if kind in ('timeout', 'network'):
        return tr('보드 주소와 Wi-Fi 연결을 확인하고 같은 네트워크에서 다시 시도하세요.')
    if kind == 'input':
        return tr('마이크 접근 권한을 확인하고 장치를 새로고침하거나 다른 입력을 선택하세요.')
    if kind == 'output':
        return tr('헤드폰 연결을 확인하고 장치를 새로고침하거나 다른 출력을 선택하세요.')
    if kind == 'quality':
        return tr('보내는 음질을 PCM으로 바꾸거나 앱 폴더의 ffmpeg/ffmpeg.exe를 확인하세요.')
    return tr('진단 탭에서 오류를 확인한 뒤 다시 시도하세요.')


def aac_wait_ms(client):
    return (client.quality_report.get('pending_ms', 0) +
            10 * (client.outbound.qsize() + client.captured.qsize()))


def session_report(c, board, input_name, output_name):
    """Keep the original diagnostic keys. Do not record samples or credentials."""
    b = c.returns
    return {
        'input': input_name, 'output': output_name, 'status': tr(c.status),
        'phase': c.phase, 'error_kind': c.error_kind, 'host': c.host,
        'input_rate': c.input_rate, 'output_rate': c.output_rate, 'target_buffer_ms': b.target_blocks * 10,
        'microphone_volume_percent': round(c.input_gain * 100),
        'microphone_gain_overrange_samples': c.input_clipped_samples,
        'return_received': b.received, 'return_lost_at_playback': b.lost, 'return_underruns': b.underruns,
        'return_late': b.late, 'return_reordered': b.reordered, 'return_discarded': b.discarded,
        'return_duplicates': b.duplicates,
        'queued_ms': b.queued_ms, 'max_return_arrival_gap_ms': round(b.max_gap_ms, 2),
        'capture_device_errors': c.capture_errors, 'playback_device_errors': c.playback_errors,
        'sent': c.sent, 'board_received': c.board_received, 'board_mic_underruns': c.board_underruns,
        'board_return_drops': c.board_return_drops, 'capture_queue_drops': c.input_drops,
        'capture_overflow_drops': c.capture_overflow_drops, 'capture_expired_drops': c.capture_expired_drops,
        'send_stale_drops': c.send_stale_drops, 'send_pressure_drops': c.send_pressure_drops,
        'socket_blocked_drops': c.socket_blocked_drops,
        'listen_rate_ppm': round(c.level.rate_ppm), 'listen_frames_removed': c.level.removed,
        'listen_frames_added': c.level.added, 'listen_step': c.level.adjust,
        'outbound_quality': c.quality.to_dict(), 'aac_processing': c.quality_report,
        'aac_queue_drops': c.quality_drops, 'send_queue_underruns': c.send_underruns,
        'listening_level': {'linked': c.listening.linked, 'db': c.listening.db, 'set_by_pc': c.listening.by_pc,
                            'phone_sets_volume': c.listening.phone_sets},
        'board_status': board,
    }
