"""A stationary voice meter. Only the UI thread computes the shape."""
from collections import deque
import math
import time
import tkinter as tk

from bridge_ui import palette, px
from i18n import tr


# Horizontal position, width, relative height, visual delay in 10 ms blocks.
# The centre reacts immediately. The flanks briefly echo earlier peaks.
_LOBES = (
    (.08, .050, .27, 9), (.22, .054, .54, 3), (.355, .036, .39, 7),
    (.50, .081, 1., 0),
    (.66, .046, .42, 4), (.785, .052, .54, 8), (.92, .036, .26, 11),
)


def _profile(x):
    return tuple(scale * math.exp(-((x - center) / width) ** 2)
                 for center, width, scale, _ in _LOBES)


def _strength(peak):
    # Give ordinary speech more space. This curve affects only the drawing.
    db = 20 * math.log10(max(peak, 1) / 32768)
    return 1 - min(1., max(0., -db / 50)) ** 1.35


def _levels(values):
    # Fast attack, then fade a peak over 140 ms. Silence stays still.
    recent = [_strength(peak) for peak in reversed(values)]
    for _, _, _, delay in _LOBES:
        tail = recent[delay:delay + 14]
        yield max((value * (1 - age / 14) for age, value in enumerate(tail)), default=0.)


def _ink(colors, fraction):
    def channel(i):
        a = int(colors.slider[i:i+2], 16)
        b = int(colors.accent[i:i+2], 16)
        return round(a + (b - a) * fraction)
    return '#%02x%02x%02x' % tuple(channel(i) for i in (1, 3, 5))


class MicWave(tk.Canvas):
    BARS = 75
    HISTORY = 40  # Hold a clipping warning for 400 ms.
    TICK_MS = 40

    def __init__(self, parent):
        super().__init__(parent, height=px(parent, 44), width=px(parent, 140),
                         highlightthickness=0, borderwidth=0, takefocus=False)
        self.source = self.timer = self._client = None
        self._muted = False
        self._bars = [self.create_line(0, 0, 0, 0, capstyle='round') for _ in range(self.BARS)]
        self._profiles = [_profile(i / (self.BARS - 1)) for i in range(self.BARS)]
        self.readout = self.create_text(0, 0, anchor='e', font=('Consolas', 10))
        self._drawn = None
        self.bind('<Map>', self._sync)
        self.bind('<Unmap>', self._detach)
        self.bind('<Destroy>', self._detach)
        self.bind('<Configure>', self._layout)
        self.bind('<<ThemeChanged>>', self._layout)
        self._layout()

    def _layout(self, _=None):
        colors = palette(self)
        self.configure(bg=colors.panel)
        self._half = px(self, 18)
        self._mid = px(self, 22)
        self._inks = [colors.border] + [_ink(colors, h / self._half) for h in range(1, self._half + 1)]
        self._heights = [None] * self.BARS
        margin = px(self, 8)
        width = self.winfo_width()
        step = max(1, (width - px(self, 104)) / (self.BARS - 1))
        self._xs = [margin + round(i * step) for i in range(self.BARS)]
        self.coords(self.readout, width - margin, self._mid)
        for bar in self._bars:
            self.itemconfigure(bar, width=max(1, min(px(self, 3), round(step * .56))))
        self._drawn = None
        self.refresh()

    def watch(self, client, muted):
        self._client, self._muted = client, muted
        self._sync()

    def _detach(self, _=None):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.source is not None:
            self.source.mic_peaks = None
            self.source = None

    def _sync(self, _=None):
        client = self._client if not self._muted and self.winfo_viewable() else None
        if client is not self.source:
            self._detach()
            if client is not None:
                self.source = client
                client.mic_peaks = deque(maxlen=self.HISTORY)
                self.timer = self.after(self.TICK_MS, self._tick)
        self.refresh()

    def _tick(self):
        self.timer = None
        if not self.source or self.source.stop_event.is_set() or not self.source.active:
            self.watch(None, self._muted)
            return
        self.refresh()
        self.timer = self.after(self.TICK_MS, self._tick)

    def refresh(self):
        c = self.source
        values = ()
        if c is not None and (c.last_capture is None or time.perf_counter() - c.last_capture < .3):
            values = tuple(c.mic_peaks)
        if self._muted:
            label = tr('음소거 중')
        elif c is None:
            label = tr('연결 대기')
        elif not values:
            label = tr('입력 대기')
        elif max(values) > 32768:
            label = tr('입력 초과')
        else:
            peak = max(values[-12:])
            label = f'{20 * math.log10(peak / 32768):.0f} dBFS' if peak >= 1 else '−∞ dBFS'
        if self._drawn == (values, label):
            return
        self._drawn = (values, label)
        colors = palette(self)
        current = max(values, default=0)
        ink = colors.error if current > 32768 else colors.accent if current else colors.muted
        self.itemconfigure(self.readout, text=label, fill=ink)
        levels = tuple(_levels(values))
        for i, (bar, x, weights) in enumerate(zip(self._bars, self._xs, self._profiles)):
            strength = sum(weight * level for weight, level in zip(weights, levels))
            height = round(self._half * min(1., strength))
            if height == self._heights[i]:
                continue
            self._heights[i] = height
            self.coords(bar, x, self._mid - height, x, self._mid + height + 1)
            self.itemconfigure(bar, fill=self._inks[height])
