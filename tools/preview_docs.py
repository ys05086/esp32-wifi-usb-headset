"""Open the real UI with example data for documentation screenshots.

python tools/preview_docs.py --view app --language en --theme dark
python tools/preview_docs.py --view setup --language ko
python tools/preview_docs.py --state timeout --language ko --capture timeout.png
python tools/preview_docs.py --view quality --scale 1.5 --capture quality.png

No audio devices, network or COM ports are opened. Real settings are not read or
written. On Windows, --capture saves only the Tk client area using Pillow with
ImageGrab.grab(window=...) support.
Without that option the preview stays open until closed manually.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import board_setup
from audio_quality import QualitySettings
from bridge_ui import enable_dpi, install_theme
from i18n import set_language, tr
from quality_dialog import show_quality


def present(window, capture, on_visible=None):
    # Keep scrollbar navigation but detach the actions, including Save and Install.
    for widget in walk(window):
        if 'command' in widget.keys() and not isinstance(widget, (tk.Scrollbar, ttk.Scrollbar)):
            widget.configure(command='')
    if capture is not None:
        window.attributes('-alpha', 0)
    window.deiconify()
    window.update()
    if on_visible:
        on_visible()
    if capture is None:
        window.wait_window()
        return

    from PIL import ImageGrab
    # The canvas can still be waiting for native paint events after Tk layout.
    painted = tk.BooleanVar(window)
    window.after(100, painted.set, True)
    window.wait_variable(painted)
    window.update()
    image = ImageGrab.grab(window=window.winfo_id())
    if image.size != (window.winfo_width(), window.winfo_height()):
        raise RuntimeError('Unexpected window capture size')
    capture.parent.mkdir(parents=True, exist_ok=True)
    image.save(capture)


def show_mic_sample(ui):
    # Polling is disabled in the preview. Attach the meter once the window
    # is visible, then supply the same synthetic 10 ms peaks for every view.
    ui.update_wave()
    wave = ui.mic_wave
    if wave.source is not None:
        wave.source.mic_peaks.extend((560, 950, 2100, 4300, 3400, 2200, 1250, 720,
                                      830, 1700, 3900, 6200, 9300, 12600, 16400))
        wave.refresh()


def show_app(root, language, config, state, capture, panel):
    # The fixture does not need a PortAudio backend or a native resampler.
    with patch.dict(sys.modules, sounddevice=SimpleNamespace(), soxr=SimpleNamespace()):
        import app
        from client import HeadsetClient

    def devices(ui):
        microphone = 'Microphone' if language == 'en' else '마이크'
        headphones = 'Headphones' if language == 'en' else '헤드폰'
        ui.inputs = {f'{microphone} (USB Audio Device) · Windows WASAPI · 0': 0}
        ui.outputs = {f'{headphones} (USB Audio Device) · Windows WASAPI · 1': 1}
        for widget, choices in [(ui.input, ui.inputs), (ui.output, ui.outputs)]:
            widget.load(choices, next(iter(choices)))

    with (patch.object(app, 'CONFIG', config), patch.object(app.App, 'refresh', devices),
          patch.object(app.App, 'poll'), patch.object(app.App, 'toggle'),
          patch.object(app.App, 'open_setup'), patch.object(HeadsetClient, 'start'),
          patch.object(app.BoardStatus, 'poll')):
        ui = app.App(root)
        ui.board.host = ui.host.get()
        if state != 'idle':
            client = ui.client = HeadsetClient(ui.board.host, None, None)
        if state == 'connected':
            client.thread = SimpleNamespace(is_alive=lambda: True)
            client.phase = 'connected'
            client.status = tr('양방향 연결됨 · 기기 소리는 선택한 출력으로 재생')
            client.sent, client.board_received, client.returns.received = 36012, 36008, 35987
            client.returns.blocks = {n: bytes(960) for n in range(8)}
            client.returns.primed = True
            client.returns.max_gap_ms = 18.4
            client.listening.linked, client.listening.phone_sets = True, True
            client.listening.db, client.listening.changes = -17.5, 1
            client.level.rate = 4 * 48000 / 1e6
            ui.board.data = {'usb_mode': 'adaptive'}
        elif state == 'timeout':
            client.phase, client.error_kind = 'error', 'timeout'
            client.status = tr('보드 응답 없음: IP·같은 네트워크·양방향 펌웨어를 확인하세요.')
            client.sent = 800
            client.stop_event.set()
            ui.board.error = 'Timeout'
        ui.open_panel(('volume', 'quality', 'diagnostics').index(panel))
        ui.language_picker.unbind('<<ComboboxSelected>>')
        root.protocol('WM_DELETE_WINDOW', root.destroy)
        root.title('ESP32 Audio Bridge · ' + ('Documentation preview' if language == 'en' else '문서 미리보기'))
        present(root, capture, lambda: show_mic_sample(ui))


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


def show_setup(root, language, capture, theme):
    with (patch.object(board_setup.SetupWindow, 'poll'), patch.object(board_setup.SetupWindow, 'run'),
          patch.object(board_setup.firmware_bundle, 'load', return_value=None)):
        ui = board_setup.SetupWindow(root, probe=False, language=language, theme=theme)
        ui.bundle = SimpleNamespace(version='6c13a6a', folder=board_setup.firmware_bundle.default_folder())
        port = 'COM5 · CH34x'
        ui.ports = {port: 'COM5'}
        ui.port['values'] = [port]
        ui.port.set(port)
        ui.port.unbind('<<ComboboxSelected>>')
        ui.apply({'firmware': '6c13a6a', 'ap_ssid': 'ESP32-Headset-1A2B', 'ap_password': 'abcd-efgh-jkmn',
                  'wifi_ssid': 'MyHomeWiFi', 'wifi_connected': True, 'router_ip': '192.168.0.50',
                  'usb_mode': 'adaptive', 'usb_mode_saved': 'adaptive'})
        ui.show()
        root.title(str(tr('ESP32 보드 설정')) + ' · ' + ('Documentation preview' if language == 'en' else '문서 미리보기'))
        present(root, capture)


def show_aac(root, language, capture, theme):
    root.withdraw()
    set_language(language)
    install_theme(root, theme)
    show_quality(root, QualitySettings('aac'), False, lambda _: None)
    window = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
    window.transient('')
    present(window, capture)


def main(default_view=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--view', choices=['app', 'setup', 'quality'], default=default_view or 'app')
    parser.add_argument('--language', choices=['en', 'ko'], default='en')
    parser.add_argument('--theme', choices=['light', 'dark'], default='light')
    parser.add_argument('--panel', choices=['volume', 'quality', 'diagnostics'], default='volume')
    parser.add_argument('--state', choices=['connected', 'idle', 'timeout'], default='connected',
                        help='Simulated connection state for the main app')
    parser.add_argument('--capture', type=Path, help='Save this window only, then exit (Windows)')
    parser.add_argument('--scale', type=float, help='Simulate a display scale, e.g. 1.5 for 150%%')
    args = parser.parse_args()
    if args.capture and sys.platform != 'win32':
        parser.error('--capture requires Windows window capture support')
    if args.scale is not None and not 0.75 <= args.scale <= 4:
        parser.error('--scale must be between 0.75 and 4')
    enable_dpi()
    with tempfile.TemporaryDirectory(prefix='esp32-doc-preview-') as folder:
        config = Path(folder) / 'settings.json'
        settings = {'language': args.language, 'theme': args.theme, 'host': '192.168.0.50'}
        config.write_text(json.dumps(settings), encoding='utf-8')
        root = tk.Tk()
        if args.capture:
            root.attributes('-alpha', 0)
        if args.scale is not None:
            root.tk.call('tk', 'scaling', args.scale * 96 / 72)
        try:
            if args.view == 'app':
                show_app(root, args.language, config, args.state, args.capture, args.panel)
            elif args.view == 'setup':
                show_setup(root, args.language, args.capture, args.theme)
            else:
                show_aac(root, args.language, args.capture, args.theme)
        finally:
            if args.capture or args.view == 'quality':
                root.destroy()


if __name__ == '__main__':
    main()
