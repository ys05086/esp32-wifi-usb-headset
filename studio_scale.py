"""Keyboard and pointer control for microphone and listening percentages."""
import tkinter as tk

from bridge_ui import palette, px


class StudioScale(tk.Canvas):
    def __init__(self, parent, variable, maximum, command):
        super().__init__(parent, width=px(parent, 120), height=px(parent, 28),
                         borderwidth=0, highlightthickness=0, takefocus=True, cursor='hand2')
        self.variable, self.maximum, self.command = variable, maximum, command
        self._inset = px(self, 12)
        self._radius = px(self, 8)
        self._edge = max(1, px(self, 2))
        self._shadow_offset = max(1, px(self, 1))
        width = px(self, 5)
        self._rail = self.create_line(0, 0, 0, 0, width=width, capstyle='round')
        self._fill = self.create_line(0, 0, 0, 0, width=width, capstyle='round')
        self._shadow = self.create_oval(0, 0, 0, 0, outline='')
        self._thumb = self.create_oval(0, 0, 0, 0, width=self._edge)
        self._ring = self.create_oval(0, 0, 0, 0, width=self._edge, state='hidden')
        self._apply_theme()
        self.bind('<<ThemeChanged>>', self._apply_theme)
        self.bind('<FocusIn>', lambda _: self.itemconfigure(self._ring, state='normal'))
        self.bind('<FocusOut>', lambda _: self.itemconfigure(self._ring, state='hidden'))
        self.bind('<Configure>', self._draw)
        self.bind('<Button-1>', self._move)
        self.bind('<B1-Motion>', self._move)
        for key in ('Left', 'Right', 'Down', 'Up', 'Home', 'End'):
            self.bind(f'<{key}>', self._key)

        # Phone volume reports write directly to the variable. Only explicit
        # user actions should send another volume command back to the board.
        self._trace = variable.trace_add('write', self._draw)
        self.bind('<Destroy>', lambda _: variable.trace_remove('write', self._trace))

    def _apply_theme(self, _=None):
        colors = palette(self)
        self.configure(background=colors.panel)
        self.itemconfigure(self._rail, fill=colors.track)
        self.itemconfigure(self._fill, fill=colors.slider)
        self.itemconfigure(self._shadow, fill=colors.shadow)
        self.itemconfigure(self._thumb, fill=colors.thumb, outline=colors.panel)
        self.itemconfigure(self._ring, outline=colors.accent)

    def get(self):
        return self.variable.get()

    def set(self, value):
        value = max(0, min(self.maximum, float(value)))
        self.variable.set(value)
        self.command(str(value))

    def _span(self):
        return max(1, self.winfo_width() - 2 * self._inset)

    def _move(self, event):
        self.focus_set()
        self.set(round((event.x - self._inset) * self.maximum / self._span()))
        return 'break'

    def _key(self, event):
        if event.keysym == 'Home':
            self.set(0)
        elif event.keysym == 'End':
            self.set(self.maximum)
        else:
            self.set(self.get() + (1 if event.keysym in ('Right', 'Up') else -1))
        return 'break'

    def _draw(self, *_):
        start, span = self._inset, self._span()
        x = start + round(span * max(0, min(1, self.get() / self.maximum)))
        y = self.winfo_height() // 2
        self.coords(self._rail, start, y, start + span, y)
        self.coords(self._fill, start, y, x, y)
        for item, radius, offset in (
            (self._shadow, self._radius + self._shadow_offset, self._shadow_offset),
            (self._thumb, self._radius, 0),
            (self._ring, self._radius + self._edge + self._shadow_offset, 0),
        ):
            self.coords(item, x - radius, y - radius + offset, x + radius, y + radius + offset)
