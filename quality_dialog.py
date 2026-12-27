"""Outbound AAC comparison controls. Changes apply on the next connection."""
import tkinter as tk
from tkinter import messagebox, ttk

from audio_quality import FRAME_SAMPLES, SAMPLE_RATES, QualitySettings, bitrates_for
from bridge_ui import ScrollPane, card, icon, install_theme, px, size_window, wrap_label
from i18n import tr


def show_quality(parent, settings, active, apply):
    window = tk.Toplevel(parent)
    window.title(tr('보내는 음질 · AAC 비교'))
    window.transient(parent)
    palette = install_theme(window)
    window.configure(bg=palette.bg)
    size_window(window, 550, 520, min_width=420, min_height=320)
    margin, gap = px(window, 20), px(window, 8)
    mode = tk.StringVar(window, settings.mode)
    rate = tk.StringVar(window, str(settings.sample_rate))
    bitrate = tk.StringVar(window, str(settings.bitrate_kbps))
    hint = tk.StringVar(window)

    def save():
        try:
            apply(QualitySettings(mode.get(), int(rate.get()), int(bitrate.get())))
        except (ValueError, OSError) as error:
            messagebox.showerror(tr('음질 설정'), str(error), parent=window)
            return
        window.destroy()

    # Keep Close and Save in reach when the available screen height is limited.
    buttons = ttk.Frame(window, style='Page.TFrame')
    buttons.pack(side='bottom', fill='x', padx=margin, pady=(gap, margin))
    pane = ScrollPane(window)
    pane.pack(fill='both', expand=True)
    body = ttk.Frame(pane.body, style='Page.TFrame', padding=(margin, margin, margin, 0))
    body.pack(fill='x')
    heading = ttk.Frame(body, style='Page.TFrame')
    heading.pack(fill='x')
    icon(heading, 'bridge').pack(side='left', padx=(0, gap))
    ttk.Label(heading, text=tr('음질 설정'), style='Title.TLabel').pack(side='left')
    subtitle = (tr('연결을 중지한 뒤 음질 설정을 바꿀 수 있어요.') if active else
                tr('보내는 음성의 샘플레이트와 AAC 압축 음질을 조절해요.\n기기에서 돌아오는 소리는 변경하지 않아요.'))
    wrap_label(body, text=subtitle, style='Subtitle.TLabel').pack(fill='x', pady=(gap, gap * 2))

    box = card(body)
    box.pack(fill='x')
    ttk.Label(box, text=tr('처리 방식'), style='Section.TLabel').pack(anchor='w')

    def update(_=None):
        sample_rate = int(rate.get())
        choices = bitrates_for(sample_rate)
        bitrate_box.configure(values=choices)
        if int(bitrate.get()) not in choices:
            bitrate.set(str(choices[-1]))
        aac = mode.get() == 'aac'
        for widget in (rate_box, bitrate_box):
            widget.configure(state='readonly' if aac and not active else 'disabled')
        if aac:
            hint.set(tr('AAC 한 프레임의 길이는 {v0:.1f} ms입니다. 압축과 복원에 추가 시간이 걸립니다.',
                        v0=FRAME_SAMPLES * 1000 / sample_rate))
        else:
            hint.set(tr('기존 PCM 경로로 전송해요. AAC 처리를 거치지 않아요.'))

    for value, label in [('pcm', tr('원음 PCM · 추가 압축 없음')), ('aac', tr('AAC 압축·복원 · 실험'))]:
        option = ttk.Radiobutton(box, text=label, variable=mode, value=value,
                                 state='disabled' if active else 'normal', command=update)
        option.pack(anchor='w', pady=(gap, 0))
        if value == settings.mode:
            selected = option

    options = ttk.Frame(box)
    options.pack(fill='x', pady=gap * 2)
    options.columnconfigure((0, 1), weight=1, uniform='quality')
    ttk.Label(options, text=tr('샘플레이트 · Hz')).grid(row=0, column=0, sticky='w')
    ttk.Label(options, text=tr('AAC 비트레이트 · kbps')).grid(row=0, column=1, sticky='w', padx=(gap, 0))
    rate_box = ttk.Combobox(options, textvariable=rate, values=SAMPLE_RATES, width=8)
    rate_box.grid(row=1, column=0, sticky='ew', padx=(0, gap), pady=(gap, 0))
    rate_box.bind('<<ComboboxSelected>>', update)
    bitrate_box = ttk.Combobox(options, textvariable=bitrate, width=8)
    bitrate_box.grid(row=1, column=1, sticky='ew', padx=(gap, 0), pady=(gap, 0))
    update()
    wrap_label(box, textvariable=hint, foreground=palette.accent).pack(fill='x')
    details = wrap_label(body, style='Subtitle.TLabel', text=tr(
        '선택한 형식으로 AAC 압축 → 복원 → 48 kHz PCM 전송\n보드 USB 형식과 Wi-Fi 전송량은 그대로예요.\n통화·메신저 앱 자체의 녹음·압축 설정을 바꾸는 기능은 아니에요.'))
    details.pack(fill='x', pady=(gap * 2, gap))
    if not active:
        ttk.Button(buttons, text=tr('저장 · 다음 연결에 적용'), style='Primary.TButton',
                   command=save).pack(side='right', padx=(gap, 0))
    close = ttk.Button(buttons, text=tr('닫기'), command=window.destroy)
    close.pack(side='right')
    window.bind('<Escape>', lambda _: window.destroy())
    window.grab_set()
    (close if active else selected).focus_set()
