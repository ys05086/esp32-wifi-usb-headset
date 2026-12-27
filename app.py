"""Windows controls for the ESP32 Wi-Fi USB audio bridge."""
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# Load NumPy with one BLAS worker before any audio import can initialize it.
# The bridge processes short PCM blocks, not large matrix products. Keep the
# setting local to this startup, including when launched from a tuned shell.
if __name__ == '__main__':
    previous_threads = os.environ.get('OPENBLAS_NUM_THREADS')
    os.environ['OPENBLAS_NUM_THREADS'] = '1'
    try:
        import numpy  # initializes the bundled OpenBLAS runtime
    finally:
        if previous_threads is None:
            os.environ.pop('OPENBLAS_NUM_THREADS', None)
        else:
            os.environ['OPENBLAS_NUM_THREADS'] = previous_threads

import sounddevice as sd

from audio_quality import QualitySettings, quality_self_test
from board_status import BoardStatus
from bridge_model import (aac_wait_ms, device_choices, device_key, duplicate_output,
                          recovery_hint, select_device, select_output, session_report)
from bridge_ui import (DevicePicker, ScrollPane, card, enable_dpi, icon, install_theme,
                       px, size_window, theme_icon, wrap_label)
from client import HeadsetClient
from i18n import LANGUAGES, WidgetText, get_language, preferred_language, set_language, tr
from microphone_level import MAX_MICROPHONE_PERCENT, microphone_db, microphone_percent
from mic_wave import MicWave
from protocol import slider_db, slider_position
from quality_dialog import show_quality
from studio_scale import StudioScale

CONFIG = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).parent / 'settings.json'


def read_settings():
    try:
        saved = json.loads(CONFIG.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


class App:
    def __init__(self, root, *, poll_board=True):
        self.root = root
        self.client = None
        self.board = BoardStatus()
        self.session_devices = None
        self.session_board = None
        self.device_error = None
        self.inputs, self.outputs = {}, {}
        self.mic_save_after = self.level_shown = None
        self.panel = 0
        self.view_state = None
        self.saved = saved = read_settings()
        self.preferred = {key: saved.get(key) for key in ('input', 'output')}
        self.output_was_duplicate = saved.get('output_was_duplicate') is True
        set_language(preferred_language(saved))
        self.language = tk.StringVar(value=LANGUAGES[get_language()])
        self.host = tk.StringVar(value=saved.get('host', '192.168.0.14'))
        self.quality = QualitySettings.restore(saved.get('quality'))
        self.quality_label = tk.StringVar()
        self.mic_volume = tk.DoubleVar(value=microphone_percent(saved.get('microphone_volume_percent', 100)))
        self.mic_volume_label = tk.StringVar()
        self.volume = tk.DoubleVar(value=80)
        self.volume_label = tk.StringVar()
        self.mute, self.deafen = tk.BooleanVar(), tk.BooleanVar()
        buffer = saved.get('buffer_ms', 80)
        self.buffer_ms = tk.StringVar(value=str(buffer) if str(buffer) in ('40', '80', '120') else '80')
        self.status, self.usb_mode = tk.StringVar(), tk.StringVar()
        self.headline, self.notice, self.stats = tk.StringVar(), tk.StringVar(), tk.StringVar()

        root.title('ESP32 Audio Bridge')
        self.theme = 'dark' if saved.get('theme') == 'dark' else 'light'
        self.colors = install_theme(root, self.theme)
        size_window(root, 1000, 644, min_width=620)
        self.gap = px(root, 8)
        self.margin = px(root, 24)
        self.build_heading()
        self.pane = ScrollPane(root)
        self.build_transport()
        self.pane.pack(fill='both', expand=True)
        self.workspace = ttk.Frame(self.pane.body, style='Page.TFrame',
                                   padding=(self.margin, self.gap * 2, self.margin, 2))
        self.workspace.pack(fill='x')
        self.build_routing()
        self.build_workbench()
        self.stacked = None
        self.workspace.bind('<Configure>', self.arrange)
        self.arrange()
        self.captions = WidgetText(root)
        self.show_microphone_volume()
        self.refresh()
        self.update_display()
        self.host.trace_add('write', lambda *_: self.update_display())
        for picker in (self.input, self.output, self.language_picker, self.buffer):
            picker.bind('<MouseWheel>', self.scroll_choices)
        root.bind('<F5>', lambda _: self.refresh())
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.poll_after = root.after(250, self.poll) if poll_board else None

    def build_heading(self):
        gap = self.gap
        row = ttk.Frame(self.root, style='Page.TFrame', padding=(self.margin, gap * 2))
        row.pack(fill='x')
        icon(row, 'bridge').pack(side='left', padx=(0, gap + 4))
        brand = ttk.Frame(row, style='Page.TFrame')
        brand.pack(side='left')
        self.brand = []
        for label in ('esp32', ' / ', 'audio bridge'):
            part = ttk.Label(brand, text=label, style='BrandSlash.TLabel' if label == ' / ' else 'Page.TLabel',
                             font=('Segoe UI Semibold', 17))
            part.pack(side='left')
            self.brand.append(part)
        row.bind('<Configure>', self.fit_heading)
        self.theme_label = tk.StringVar()
        self.theme_button = ttk.Button(row, style='Theme.TButton', compound='left',
                                       textvariable=self.theme_label, command=self.toggle_theme)
        self.theme_button.pack(side='right', padx=(gap, 0))
        self.draw_theme_button()
        self.language_picker = ttk.Combobox(row, textvariable=self.language, values=list(LANGUAGES.values()),
                                            state='readonly', width=8)
        self.language_picker.pack(side='right')
        self.language_picker.bind('<<ComboboxSelected>>', self.change_language)
        self.head_status = ttk.Label(row, textvariable=self.headline, style='Subtitle.TLabel')
        self.head_status.pack(side='right', padx=gap)
        ttk.Separator(self.root).pack(fill='x', padx=self.margin)

    def fit_heading(self, event):
        compact = event.width < px(self.root, 736)
        if compact != getattr(self, 'compact', None):
            self.compact = compact
            for part in self.brand:
                part.configure(font=('Segoe UI Semibold', 12 if compact else 17))

    def draw_theme_button(self):
        self.theme_label.set(tr('라이트 모드') if self.theme == 'dark' else tr('다크 모드'))
        self.mode_icon = theme_icon(self.root)
        self.theme_button.configure(image=self.mode_icon)

    def toggle_theme(self):
        self.theme = 'light' if self.theme == 'dark' else 'dark'
        self.colors = install_theme(self.root, self.theme)
        self.draw_theme_button()
        self.play_icon = self.transport_icon(False)
        self.stop_icon = self.transport_icon(True)
        self.view_state = None
        self.show_microphone_volume()
        self.update_display()
        self.save_settings(theme=self.theme)

    def build_routing(self):
        gap = self.gap
        self.routing = ttk.Frame(self.workspace, style='Page.TFrame')
        connection = card(self.routing, 18)
        connection.pack(fill='x')
        row = ttk.Frame(connection)
        row.pack(fill='x')
        ttk.Label(row, text=tr('ESP32 주소'), style='Section.TLabel').pack(side='left')
        ttk.Button(row, text=tr('보드 설정…'), style='Compact.TButton', command=self.open_setup).pack(side='right')
        self.host_entry = ttk.Entry(connection, textvariable=self.host, width=16, font=('Consolas', 11))
        self.host_entry.pack(fill='x', pady=(gap + 4, gap))
        self.usb_label = wrap_label(connection, textvariable=self.usb_mode, style='Hint.TLabel')
        self.usb_label.pack(fill='x')
        devices = card(self.routing, 18)
        devices.pack(fill='both', expand=True, pady=(gap * 2, 0))
        row = ttk.Frame(devices)
        row.pack(fill='x')
        ttk.Label(row, text=tr('오디오 연결'), style='Section.TLabel').pack(side='left')
        self.refresh_button = ttk.Button(row, text=tr('장치 새로고침'), style='Compact.TButton', command=self.refresh)
        self.refresh_button.pack(side='right')
        self.input = self.device_picker(devices, tr('마이크 입력'), 'IN')
        self.output = self.device_picker(devices, tr('헤드폰 출력'), 'OUT')
        self.route_info = ttk.Label(devices, style='Summary.TLabel', anchor='center')
        self.route_info.pack(side='bottom', fill='x', pady=(gap * 2, 0))

    def device_picker(self, parent, label, tag):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(self.gap * 2, self.gap))
        ttk.Label(row, text=label).pack(side='left')
        ttk.Label(row, text=tag, style='Tag.TLabel').pack(side='right')
        picker = DevicePicker(parent, state='readonly', width=12, font=('Malgun Gothic', 9))
        picker.pack(fill='x')
        picker.bind('<<ComboboxSelected>>', self.device_selected)
        return picker

    def scroll_choices(self, event):
        # Never change an audio device when scrolling the workspace.
        self.pane.scroll_wheel(event)
        return 'break'

    def arrange(self, event=None):
        stacked = event is not None and event.width < px(self.root, 854)
        if self.stacked == stacked:
            return
        self.stacked = stacked
        self.workspace.columnconfigure(0, weight=1 if stacked else 0, minsize=0 if stacked else px(self.root, 370))
        self.workspace.columnconfigure(1, weight=0 if stacked else 1)
        self.routing.grid(row=0, column=0, sticky='nsew', padx=(0, 0 if stacked else self.gap * 2))
        self.bench.grid(row=int(stacked), column=int(not stacked), sticky='nsew',
                        pady=(self.gap * 2 if stacked else 0, 0))
        self.notice_label.master.columnconfigure(2, weight=0 if stacked else 1)
        if stacked:
            self.notice_label.grid(row=1, column=0, columnspan=3, sticky='ew', pady=(self.gap, 0))
        else:
            self.notice_label.grid(row=0, column=2, columnspan=1, sticky='ew', pady=0)

    def build_workbench(self):
        gap = self.gap
        self.bench = card(self.workspace, 18)
        tabs = ttk.Frame(self.bench)
        tabs.pack(fill='x')
        self.tabs = []
        for i, title in enumerate([tr('음량 조절'), tr('지연 · 음질'), tr('진단')]):
            button = ttk.Button(tabs, text=title, command=lambda n=i: self.open_panel(n))
            button.pack(side='left', padx=(0, gap))
            for key, step in [('Left', -1), ('Right', 1)]:
                button.bind(f'<{key}>', lambda _, n=i+step: self.open_panel(n % 3, focus=True))
            button.bind('<Home>', lambda _: self.open_panel(0, focus=True))
            button.bind('<End>', lambda _: self.open_panel(2, focus=True))
            self.tabs.append(button)
        ttk.Separator(self.bench).pack(fill='x', pady=(gap * 2, 0))
        self.pages = [ttk.Frame(self.bench, padding=(gap, gap * 2, gap, gap)) for _ in self.tabs]
        self.build_mix(self.pages[0])
        self.build_quality(self.pages[1])
        self.build_diagnostics(self.pages[2])
        self.open_panel(0)

    def open_panel(self, index, focus=False):
        self.pages[self.panel].pack_forget()
        self.panel = index
        for i, button in enumerate(self.tabs):
            button.configure(style='Active.TButton' if i == index else 'Tab.TButton')
        self.pages[index].pack(fill='both', expand=True)
        if focus:
            self.tabs[index].focus_set()
        if hasattr(self, 'captions'):
            self.update_display()

    def panel_heading(self, parent, tag, title):
        ttk.Label(parent, text=tag, style='Tag.TLabel').pack(anchor='w')
        ttk.Label(parent, text=title, style='Panel.TLabel').pack(anchor='w', pady=(2, self.gap))

    def build_mix(self, page):
        gap = self.gap
        self.panel_heading(page, 'MIXER', tr('마이크와 기기 소리'))
        self.mic_scale, self.input_mute = self.channel(
            page, tr('보낼 소리'), self.mic_volume_label, self.mute, self.mic_volume,
            MAX_MICROPHONE_PERCENT, self.microphone_volume_moved)
        row = ttk.Frame(page)
        row.pack(fill='x')
        self.gain_note = wrap_label(row, style='Hint.TLabel')
        self.gain_note.pack(side='left', fill='x', expand=True)
        ttk.Button(row, text=tr('100%로'), style='Compact.TButton',
                   command=self.reset_microphone_volume).pack(side='right', padx=(gap, 0))
        ttk.Separator(page).pack(fill='x', pady=(gap, 0))
        self.volume_scale, self.output_mute = self.channel(
            page, tr('기기 소리'), self.volume_label, self.deafen, self.volume, 100, self.volume_moved)
        self.listen_note = wrap_label(page, style='Hint.TLabel')
        self.listen_note.pack(fill='x')

    def channel(self, parent, title, value, muted, variable, maximum, command):
        gap = self.gap
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=gap)
        ttk.Label(row, text=title, style='Section.TLabel').pack(side='left')
        mute = ttk.Checkbutton(row, style='Mute.TCheckbutton', variable=muted, command=self.controls)
        mute.pack(side='right')
        ttk.Label(row, textvariable=value, style='Value.TLabel').pack(side='right', padx=gap * 2)
        if variable is self.mic_volume:
            self.mic_wave = MicWave(parent)
            self.mic_wave.pack(fill='x', pady=(0, gap // 2))
        scale = StudioScale(parent, variable, maximum, command)
        scale.pack(fill='x')
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(0, gap))
        ends = []
        for side, percent in [('left', 0), ('right', maximum)]:
            label = ttk.Label(row, text=f'{percent}%', style='Hint.TLabel')
            label.pack(side=side, padx=gap)
            ends.append(label)
        if variable is self.volume:
            self.listening_ends = ends
        return scale, mute

    def build_quality(self, page):
        gap = self.gap
        self.panel_heading(page, 'LATENCY  /  QUALITY', tr('지연 · 음질'))
        row = ttk.Frame(page)
        row.pack(fill='x', pady=gap)
        ttk.Label(row, text=tr('듣기 버퍼'), style='Section.TLabel').pack(side='left')
        ttk.Label(row, text='ms', style='Hint.TLabel').pack(side='right', padx=(gap, 0))
        self.buffer = ttk.Combobox(row, state='readonly', width=5, textvariable=self.buffer_ms,
                                   values=('40', '80', '120'))
        self.buffer.pack(side='right')
        self.buffer.bind('<<ComboboxSelected>>', lambda _: self.update_display())
        wrap_label(page, text=tr('기본은 80 ms입니다. 지연을 줄이려면 40 ms, 소리가 자주 끊기면 120 ms를 시도하세요.'),
                   style='Hint.TLabel').pack(fill='x')
        ttk.Separator(page).pack(fill='x', pady=gap * 2)
        row = ttk.Frame(page)
        row.pack(fill='x')
        ttk.Label(row, textvariable=self.quality_label, style='Section.TLabel').pack(side='left')
        ttk.Button(row, text=tr('보내는 음질…'), command=self.edit_quality).pack(side='right')
        self.quality_note = wrap_label(page, style='Hint.TLabel')
        self.quality_note.pack(fill='x', pady=gap)
        self.lock_note = wrap_label(page, style='Accent.TLabel')
        self.lock_note.pack(fill='x', pady=gap)

    def build_diagnostics(self, page):
        self.panel_heading(page, 'DIAGNOSTICS', tr('연결 진단'))
        wrap_label(page, textvariable=self.status, style='Accent.TLabel').pack(fill='x', pady=self.gap)
        wrap_label(page, textvariable=self.stats).pack(fill='x')
        self.diagnostics = ttk.Button(page, text=tr('진단 저장'), command=self.save_diagnostics)
        self.diagnostics.pack(anchor='w', pady=self.gap * 2)
        wrap_label(page, text=tr('음성 녹음 없이 장치 이름과 연결 통계를 JSON으로 저장합니다.'),
                   style='Hint.TLabel').pack(fill='x')

    def build_transport(self):
        gap = self.gap
        row = ttk.Frame(self.root, style='Page.TFrame', padding=(self.margin, gap * 2))
        row.pack(side='bottom', fill='x')
        row.columnconfigure(1, weight=2)
        row.columnconfigure(2, weight=1)
        self.play_icon = self.transport_icon(False)
        self.stop_icon = self.transport_icon(True)
        self.button = ttk.Button(row, command=self.toggle, width=14, compound='left', style='Primary.TButton')
        self.button.grid(row=0, column=0, ipady=gap // 2)
        cells = ttk.Frame(row, style='Page.TFrame')
        cells.grid(row=0, column=1, sticky='ew', padx=(gap * 3, gap))
        ttk.Separator(cells, orient='vertical').grid(row=0, column=0, rowspan=2, sticky='ns', padx=(0, gap))
        self.metrics = []
        for i, title in enumerate([tr('재생 대기'), tr('수신 패킷'), tr('재생 시 누락'), tr('버퍼 부족')], 1):
            cells.columnconfigure(i, weight=1, uniform='metrics')
            ttk.Label(cells, text=title, style='Subtitle.TLabel', anchor='center', width=1).grid(
                row=0, column=i, sticky='ew')
            value = tk.StringVar()
            ttk.Label(cells, textvariable=value, style='Metric.TLabel', anchor='center', width=1).grid(
                row=1, column=i, sticky='ew', pady=(gap // 2, 0))
            self.metrics.append(value)
        self.notice_label = wrap_label(row, textvariable=self.notice, style='Subtitle.TLabel')

    def transport_icon(self, stop):
        size = px(self.root, 10)
        image = tk.PhotoImage(master=self.root, width=size * 2, height=size)
        for y in range(size):
            width = size if stop else 1 + min(y, size - y - 1) * 2
            image.put(self.colors.error if stop else self.colors.green, to=(0, y, width, y + 1))
        return image

    def change_language(self, _=None):
        language = next(key for key, label in LANGUAGES.items() if label == self.language.get())
        set_language(language)
        self.captions.refresh()
        self.draw_theme_button()
        self.view_state = None
        self.show_microphone_volume()
        self.update_display()
        self.save_settings(language=language)

    def write_settings(self, **changes):
        # A pending gain write should not put a stale device choice back.
        saved = {**self.saved, **read_settings(), **changes}
        with tempfile.NamedTemporaryFile(dir=CONFIG.parent, prefix='.bridge-', delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
            path.replace(CONFIG)
            self.saved = saved
        finally:
            path.unlink(missing_ok=True)

    def save_settings(self, **changes):
        try:
            self.write_settings(**changes)
        except OSError as error:
            messagebox.showerror(tr('설정 저장'), str(error), parent=self.root)

    def refresh(self):
        if self.client and self.client.active:
            return
        try:
            self.inputs, self.outputs = device_choices(sd.query_devices(), sd.query_hostapis())
            self.device_error = None
        except Exception as error:
            self.inputs, self.outputs = {}, {}
            self.device_error = str(error)
        for picker, choices, key in [(self.input, self.inputs, 'input'), (self.output, self.outputs, 'output')]:
            current = picker.selected()
            if current:
                self.preferred[key] = device_key(current)
            if key == 'output':
                selected = select_output(choices, current, self.preferred[key], self.output_was_duplicate)
            else:
                selected = select_device(choices, current, self.preferred[key])
            picker.load(choices, selected)
        self.update_display()

    def device_selected(self, event):
        key = 'input' if event.widget == self.input else 'output'
        selected = event.widget.selected()
        if not selected or (self.client and self.client.active):
            return
        self.preferred[key] = device_key(selected)
        if key == 'output':
            self.output_was_duplicate = duplicate_output(self.outputs, selected)
            self.save_settings(output=self.preferred[key], output_was_duplicate=self.output_was_duplicate)
        else:
            self.save_settings(input=self.preferred[key])
        event.widget.selection_clear()
        self.update_display()

    def controls(self):
        if self.client and (self.session_devices is None or self.client.active):
            self.client.mic_muted = self.mute.get()
            self.client.return_muted = self.deafen.get()
            self.client.output_gain = self.volume.get() / 100
            self.client.input_gain = microphone_percent(self.mic_volume.get()) / 100
        self.controls_for_language()
        self.update_wave()

    def show_microphone_volume(self):
        percent = microphone_percent(self.mic_volume.get())
        db = microphone_db(percent)
        label = tr('무음') if db is None else f'{db:+.1f} dB'
        self.mic_volume_label.set(f'{percent}%  ·  {label}')
        if percent > 100:
            self.gain_note.configure(text=tr('소리가 찢어지면 마이크 음량을 낮추세요.'), foreground=self.colors.amber)
        else:
            self.gain_note.configure(text=tr('PC 마이크에서 USB 기기로 보냅니다.'), foreground=self.colors.muted)

    def microphone_volume_moved(self, _=None):
        self.show_microphone_volume()
        self.controls()
        if self.mic_save_after is not None:
            self.root.after_cancel(self.mic_save_after)
        self.mic_save_after = self.root.after(400, self.save_microphone_volume)

    def reset_microphone_volume(self):
        self.mic_scale.set(100)

    def save_microphone_volume(self):
        if self.mic_save_after is not None:
            self.root.after_cancel(self.mic_save_after)
        self.mic_save_after = None
        self.save_settings(microphone_volume_percent=microphone_percent(self.mic_volume.get()))

    def volume_moved(self, _=None):
        self.controls()
        if self.client and self.client.active and self.client.listening.linked:
            self.client.listening.set(slider_db(self.volume.get()), time.monotonic())
            self.level_shown = None
        self.show_level()

    def show_level(self):
        level = self.client.listening if self.client and self.client.active else None
        if level and level.linked:
            if not level.pending and level.changes != self.level_shown:
                self.volume.set(slider_position(level.db))
                self.level_shown = level.changes
            db = slider_db(self.volume.get()) if level.pending else level.db
            label = tr('무음') if db is None else f'{db:.1f} dB'
            note = tr('보드와 음량 연동 중') if not level.phone_sets else tr('휴대폰 음량과 연동 중')
            if level.by_pc:
                note = tr('PC에서 보드 음량을 조절했습니다.')
        else:
            self.level_shown = None
            label = f'{self.volume.get():.0f}%'
            note = tr('USB 기기에서 PC 헤드폰으로 재생합니다.')
        if label != self.volume_label.get() or note != self.listen_note.cget('text'):
            self.volume_label.set(label)
            self.listen_note.configure(text=note)
        endpoints = (tr('무음'), '0 dB') if level and level.linked else ('0%', '100%')
        for caption, text in zip(self.listening_ends, endpoints):
            if caption.cget('text') != text:
                caption.configure(text=text)

    def edit_quality(self):
        def apply(value):
            self.write_settings(quality=value.to_dict())
            self.quality = value
            self.update_display()
        show_quality(self.root, self.quality, bool(self.client and self.client.active), apply)

    def open_setup(self):
        if getattr(sys, 'frozen', False):
            command = [str(Path(sys.executable).with_name('ESP32BoardSetup.exe'))]
        else:
            command = [sys.executable, str(Path(__file__).with_name('board_setup.py'))]
        command.extend(['--language', get_language()])
        try:
            subprocess.Popen(command)
        except OSError as error:
            messagebox.showerror(tr('보드 설정'), str(error), parent=self.root)

    def readiness(self):
        try:
            ipaddress.IPv4Address(self.host.get().strip())
        except ValueError:
            return 'host', tr('올바른 보드 IPv4 주소를 입력하세요')
        if self.device_error is not None:
            return 'devices', tr('장치 목록을 읽지 못했습니다. 장치를 새로고침하세요.')
        if not self.inputs or not self.outputs:
            return 'devices', tr('마이크와 헤드폰을 연결한 뒤 장치를 새로고침하세요.')
        if self.output.selected() not in self.outputs:
            if not self.preferred['output']:
                return 'output', tr('헤드폰 출력을 선택하세요. 다음 실행부터 이 장치를 기억합니다.')
            return 'output', tr('저장한 출력을 확인할 수 없습니다. 헤드폰 출력을 다시 선택하세요.')
        if self.input.selected() not in self.inputs:
            return 'devices', tr('이전 장치를 찾지 못했습니다. 입력과 출력을 다시 선택하세요.')
        return None, ''

    def toggle(self):
        if self.client and self.client.active:
            self.client.stop()
            self.update_display()
            return
        # A USB change can reassign a PortAudio index while the window stays open.
        # Resolve the saved names and host APIs again before opening either stream.
        self.refresh()
        if self.readiness()[0]:
            self.update_display()
            return
        host = self.host.get().strip()
        mic, headphones = self.input.selected(), self.output.selected()
        try:
            self.client = HeadsetClient(host, self.inputs[mic], self.outputs[headphones],
                                        int(self.buffer_ms.get()), self.quality)
            self.session_devices = self.session_board = self.level_shown = None
            self.controls()
            self.client.start()
        except Exception as error:
            messagebox.showerror(tr('연결'), str(error), parent=self.root)
            return
        self.session_devices = mic, headphones
        self.session_board = self.board.report(host)
        self.update_display()
        self.save_settings(host=host, input=device_key(mic), output=device_key(headphones),
                           output_was_duplicate=duplicate_output(self.outputs, headphones),
                           buffer_ms=int(self.buffer_ms.get()), quality=self.quality.to_dict(),
                           microphone_volume_percent=microphone_percent(self.mic_volume.get()))

    def save_diagnostics(self):
        if not self.client:
            return
        # Snapshot before the file dialog. A stopped session must not acquire
        # replacement device names or a different board from the next setup.
        devices = self.session_devices or (self.input.selected(), self.output.selected())
        report = session_report(self.client, self.session_board, *devices)
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension='.json',
                                            initialfile='esp32-audio-diagnostics.json',
                                            filetypes=[('JSON', '*.json')])
        if path:
            try:
                Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            except OSError as error:
                messagebox.showerror(tr('진단 저장'), str(error), parent=self.root)

    def poll(self):
        self.board.poll(self.host.get())
        self.update_display()
        self.poll_after = self.root.after(250, self.poll)

    def update_display(self):
        c = self.client
        active = bool(c and c.active)
        phase = c.phase if c else 'idle'
        if active and c.stop_event.is_set():
            phase = 'stopping'
        invalid, hint = self.readiness() if not active else (None, '')
        board = self.board.label if self.board.host == self.host.get().strip() else tr('USB 모드 · 확인 중…')
        if c and self.board.host == c.host and active:
            self.session_board = self.board.report()

        # Keep the 4 Hz refresh cheap and avoid disturbing focus and selection.
        state = (phase, active, invalid, hint, board, self.quality, self.buffer_ms.get(), self.panel,
                 c.error_kind if c else None, self.device_error)
        if state != self.view_state:
            self.view_state = state
            self.usb_mode.set(board)
            self.usb_label.configure(foreground=self.colors.amber if self.board.error else self.colors.muted)
            self.host_entry.configure(state='disabled' if active else 'normal')
            self.host_entry.state(['invalid' if invalid == 'host' else '!invalid'])
            for widget in (self.input, self.output, self.buffer):
                widget.configure(state='disabled' if active else 'readonly')
            self.output.state(['invalid' if invalid == 'output' else '!invalid'])
            self.refresh_button.configure(state='disabled' if active else 'normal')
            self.diagnostics.configure(state='normal' if c else 'disabled')
            self.quality_label.set(self.quality.label)
            self.route_info.configure(text=tr('{v0}  ·  듣기 버퍼 {v1} ms', v0=self.quality.mode.upper(),
                                              v1=self.buffer_ms.get()))
            self.lock_note.configure(text=tr('연결을 중지한 뒤 음질 설정을 바꿀 수 있어요.') if active else '')
            self.render_connection(phase, active, invalid, hint)
            self.controls_for_language()
        self.show_level()
        self.update_metrics(active)
        self.update_wave()

    def update_wave(self):
        c = self.client
        visible = self.panel == 0 and getattr(c, 'active', False) and not c.stop_event.is_set()
        self.mic_wave.watch(c if visible else None, self.mute.get())

    def controls_for_language(self):
        for button, muted in [(self.input_mute, self.mute), (self.output_mute, self.deafen)]:
            button.configure(text=tr('음소거 해제') if muted.get() else tr('음소거'))

    def render_connection(self, phase, active, invalid, hint):
        action = tr('연결 중지') if active else tr('연결 시작')
        color = self.colors.muted
        if invalid:
            title, note, color = tr('설정 확인'), hint, self.colors.amber
        elif phase == 'error':
            title, note, color = tr('연결 실패'), recovery_hint(self.client.error_kind), self.colors.error
            action = tr('다시 연결')
        elif phase == 'connected':
            title, color = tr('양방향 연결됨'), self.colors.green
            note = tr('재생 대기는 PC 버퍼에 쌓인 시간입니다. 전체 지연과 다릅니다.')
        elif phase == 'delayed':
            title, color = tr('응답 지연'), self.colors.amber
            note = tr('연결 복구를 기다리고 있습니다. Wi-Fi 상태를 확인하세요.')
        elif phase == 'stopping':
            title, note = tr('연결 종료 중'), tr('오디오 장치를 닫고 있습니다.')
        elif phase in ('starting', 'waiting'):
            title, color = tr('연결 중'), self.colors.accent
            note = tr('보드 응답 대기') if phase == 'waiting' else tr('연결 준비 중')
        elif phase == 'stopped':
            title, note = tr('연결 종료'), tr('이전 연결의 통계입니다. 다시 연결하면 초기화됩니다.')
        else:
            title, note = tr('연결 대기'), tr('ESP32의 USB 포트를 소리를 들을 기기에 연결하세요.')
        self.headline.set('●  ' + title)
        self.head_status.configure(foreground=color)
        self.notice.set(note)
        self.notice_label.configure(foreground=color if color in (self.colors.amber, self.colors.error) else self.colors.muted)
        self.button.configure(text=action, image=self.stop_icon if active else self.play_icon,
                              style='Stop.TButton' if active else 'Primary.TButton',
                              state='disabled' if invalid or phase == 'stopping' else 'normal')

    def update_metrics(self, active):
        c = self.client
        status = tr(c.status) if c else self.device_error or self.notice.get()
        if self.status.get() != status:
            self.status.set(status)
        values = ('—',) * 4
        if c and (c.returns.received or c.phase == 'connected'):
            b = c.returns
            values = (f'{b.queued_ms} ms', f'{b.received:,}', f'{b.lost:,}', f'{b.underruns:,}')
        for var, value in zip(self.metrics, values):
            if var.get() != value:
                var.set(value)
        if self.panel == 1:
            note = tr('원음 PCM · 추가 압축 없음')
            if self.quality.mode == 'aac':
                note = (tr('AAC · 송신 대기 약 {v0:.0f} ms (전체 지연은 별도)', v0=aac_wait_ms(c)) if active
                        else tr('AAC는 추가 지연이 생겨요. 낮은 샘플레이트일수록\n한 블록을 모으는 시간이 길어질 수 있어요.'))
            if self.quality_note.cget('text') != note:
                self.quality_note.configure(text=note)
        if self.panel == 2:
            details = self.diagnostic_text(c) if c else tr('연결을 한 번 시작한 뒤 저장해 주세요.')
            if details != self.stats.get():
                self.stats.set(details)

    def diagnostic_text(self, c):
        b = c.returns
        lines = [
            tr('입력 {v0} Hz → 전송 48000 Hz → 출력 {v1} Hz', v0=c.input_rate, v1=c.output_rate),
            tr('송신 {v0} · 보드 수신 {v1} · 보드 버퍼 부족 {v2}', v0=c.sent, v1=c.board_received, v2=c.board_underruns),
            tr('최대 수신 간격 {v0:.1f} ms · 늦은 패킷 {v1} · 순서 복원 {v2}', v0=b.max_gap_ms, v1=b.late, v2=b.reordered),
            tr('입력 오류 {v0} · 출력 오류 {v1} · 마이크 범위 초과 {v2}', v0=c.capture_errors,
               v1=c.playback_errors, v2=c.input_clipped_samples),
            tr('송신 부족 {v0} · 마이크 큐 포화 {v1} · UDP 송신 실패 {v2}', v0=c.send_underruns,
               v1=c.capture_overflow_drops, v2=c.socket_blocked_drops),
            tr('오래된 음성 폐기 {v0} · 대기열 조절 {v1} · 수신 중복 {v2}',
               v0=c.capture_expired_drops + c.send_stale_drops, v1=c.send_pressure_drops, v2=b.duplicates),
            tr('듣기 속도 보정 {v0:+.0f} ppm (−{v1}/+{v2} 프레임)', v0=c.level.rate_ppm, v1=c.level.removed, v2=c.level.added),
        ]
        if c.quality.mode == 'aac':
            lines.append(tr('AAC 버림 {v0}', v0=c.quality_drops))
        return '\n\n'.join(lines)

    def close(self):
        self.mic_wave.watch(None, False)
        if self.poll_after is not None:
            self.root.after_cancel(self.poll_after)
        if self.client:
            self.client.stop()
        if self.mic_save_after is not None:
            self.save_microphone_volume()
        self.root.destroy()


def main():
    option = sys.argv[1] if len(sys.argv) == 3 else None
    if option == '--quality-self-test':
        report = quality_self_test()
        Path(sys.argv[2]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        return 0 if report['ok'] else 1
    enable_dpi()
    root = tk.Tk()
    if option not in ('--self-test', '--audio-self-test', '--aac-audio-self-test'):
        App(root)
        root.mainloop()
        return 0

    root.withdraw()
    application = App(root, poll_board=False)
    try:
        if option != '--self-test':
            from audio_diagnostics import audio_self_test
            quality = QualitySettings('aac') if option == '--aac-audio-self-test' else None
            mic = application.inputs.get(application.input.selected())
            headphones = application.outputs.get(application.output.selected())
            if mic is None or headphones is None:
                report = {'ok': False, 'status': application.readiness()[1]}
            else:
                report = audio_self_test(mic, headphones, quality)
        else:
            panels = []
            for index, tab in enumerate(application.tabs):
                tab.invoke()
                root.update_idletasks()
                if application.panel == index and application.pages[index].winfo_manager() == 'pack':
                    panels.append(tab.cget('text'))
            report = {'inputs': len(application.inputs), 'outputs': len(application.outputs),
                      'ok': len(panels) == 3 and application.device_error is None,
                      'theme': application.theme,
                      'output_restored': bool(application.saved.get('output') and
                                              device_key(application.output.selected()) == application.saved['output']),
                      'requested_height': root.winfo_reqheight(), 'panels': panels,
                      'quality': application.quality.to_dict()}
        Path(sys.argv[2]).write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
        return 0 if report['ok'] else 1
    finally:
        application.close()


if __name__ == '__main__':
    sys.exit(main())
