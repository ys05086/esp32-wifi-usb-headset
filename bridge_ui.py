"""Common Windows/Tk presentation. No audio, device or program state here."""
from dataclasses import dataclass
import sys
import tkinter as tk
from tkinter import ttk


@dataclass(frozen=True)
class Palette:
    bg: str
    panel: str
    text: str
    muted: str
    accent: str
    line: str
    green: str
    amber: str
    error: str
    lavender: str
    mint: str
    field: str
    border: str
    hover: str
    track: str
    slider: str
    thumb: str
    shadow: str


LIGHT = Palette(
    bg='#F5F3F7', panel='#FFFEFD', text='#363347', muted='#676076', accent='#72609E',
    line='#E6E2EC', green='#347461', amber='#925326', error='#A54450', lavender='#EAE3F5',
    mint='#EDF6F1', field='#FFFEFD', border='#DBD5E4', hover='#F3EFF8', track='#EEEAF3',
    slider='#B9A4D3', thumb='#9E83BC', shadow='#DED6E6')
DARK = Palette(
    bg='#16171F', panel='#20212C', text='#EEEAF5', muted='#BCB6CB', accent='#C6AFF0',
    line='#393A4A', green='#A0D9C1', amber='#EFC18F', error='#F2A8B5', lavender='#393047',
    mint='#263F39', field='#292A38', border='#4D4A60', hover='#32303F', track='#403B50',
    slider='#A68ACA', thumb='#C6AFF0', shadow='#11121A')


def palette(widget):
    return getattr(widget._root(), '_bridge_colors', LIGHT)


def _title_bar(window):
    """Match the native caption where Windows supports dark title bars."""
    if sys.platform != 'win32' or not window.winfo_exists():
        return
    import ctypes
    try:
        handle = ctypes.c_void_p(int(window.wm_frame(), 0))
        enabled = ctypes.c_int(palette(window) is DARK)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
    except (AttributeError, OSError, ValueError, tk.TclError):
        pass


def enable_dpi():
    """Use Windows system DPI before creating the first Tk window."""
    if sys.platform == 'win32':
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def px(widget, logical_pixels):
    return round(logical_pixels * widget.winfo_fpixels('1i') / 96)


def size_window(window, width, height, min_width=600, min_height=440):
    # Leave room for the title bar and taskbar even at 150% on a laptop.
    available_w = max(1, window.winfo_screenwidth() - px(window, 32))
    available_h = max(1, window.winfo_screenheight() - px(window, 100))
    w, h = min(available_w, px(window, width)), min(available_h, px(window, height))
    window.minsize(min(w, px(window, min_width)), min(h, px(window, min_height)))
    window.geometry(f'{w}x{h}')


def _tile(window, radius, fill, edge, outside, center=26):
    """An antialiased, stretchable Tk border. Only the small corners stay fixed."""
    size = 2 * radius + center
    tile = tk.PhotoImage(master=window, width=size, height=size)

    def blend(a, b, amount):
        if amount <= 0:
            return a
        if amount >= 1:
            return b
        channels = []
        for i in (1, 3, 5):
            start, end = int(a[i:i+2], 16), int(b[i:i+2], 16)
            channels.append(round(start + (end - start) * amount))
        return '#%02x%02x%02x' % tuple(channels)

    rows = []
    for y in range(size):
        dy = max(0, radius - min(y, size - 1 - y) - .5)
        row = []
        for x in range(size):
            dx = max(0, radius - min(x, size - 1 - x) - .5)
            distance = (dx*dx + dy*dy) ** .5 - radius
            row.append(blend(blend(fill, edge, distance + 1.5), outside, distance + .5))
        rows.append('{' + ' '.join(row) + '}')
    tile.put(' '.join(rows))
    return tile


def install_theme(window, theme=None):
    """Build each ttk theme once per interpreter. Switching keeps live widgets intact."""
    root = window._root()
    colors = palette(root) if theme is None else (DARK if theme == 'dark' else LIGHT)
    root._bridge_colors = colors
    window.configure(bg=colors.bg)
    window.after_idle(_title_bar, window)
    name = 'bridge-dark' if colors is DARK else 'bridge-light'
    style = ttk.Style(root)
    if style.theme_use() == name:
        return colors
    if name not in style.theme_names():
        style.theme_create(name, parent='clam')
        style.theme_use(name)
        tiles = {}
        if not hasattr(root, '_bridge_tiles'):
            root._bridge_tiles = {}
        root._bridge_tiles[name] = tiles
        _build_theme(root, style, colors, tiles)
    else:
        style.theme_use(name)

    # Tk uses a separate Listbox for the open combobox, including ones that
    # were opened before this switch. Apply both present and future colours.
    options = {'background': colors.field, 'foreground': colors.text,
               'selectBackground': colors.accent, 'selectForeground': colors.panel}
    for key, value in options.items():
        root.option_add('*TCombobox*Listbox.' + key, value)
    def refresh_popups(widget):
        if isinstance(widget, ttk.Combobox):
            path = str(widget) + '.popdown.f.l'
            if root.tk.call('winfo', 'exists', path):
                for key, value in options.items():
                    root.tk.call(path, 'configure', '-' + key.lower(), value)
        for child in widget.winfo_children():
            refresh_popups(child)
    refresh_popups(root)
    return colors


def _build_theme(root, style, c, tiles):
    dark = c is DARK
    family = 'Malgun Gothic' if sys.platform == 'win32' else 'TkDefaultFont'
    body, small, bold = (family, 10), (family, 9), (family, 10, 'bold')

    def p(n):
        return px(root, n)

    def element(name, radius, fill, edge, outside, states=()):
        radius = p(radius)

        def tile(color, line):
            key = radius, color, line, outside
            if key not in tiles:
                tiles[key] = _tile(root, *key, center=52 if name == 'Panel.surface' else 12)
            return tiles[key]
        variants = [(state, tile(color, line)) for state, color, line in states]
        style.element_create(name, 'image', tile(fill, edge), *variants,
                             border=radius+1, width=2*radius+2, height=2*radius+2, padding=0, sticky='nsew')

    style.configure('.', font=body, background=c.panel, foreground=c.text,
                    selectbackground=c.accent, selectforeground=c.panel, focuscolor=c.accent)
    for name in ('TCombobox*Listbox', 'TCombobox', 'TEntry'):
        root.option_add('*' + name + '.font', body)
    style.configure('Page.TFrame', background=c.bg)
    element('Panel.surface', 16, c.panel, c.line, c.bg)
    style.layout('Card.TFrame', [('Panel.surface', {'sticky': 'nswe'})])
    style.configure('Card.TFrame', background=c.panel)
    element('Summary.surface', 8, c.mint, c.mint, c.panel)
    style.layout('Summary.TLabel', [('Summary.surface', {'sticky': 'nswe', 'children': [
        ('Label.padding', {'sticky': 'nswe', 'children': [('Label.label', {'sticky': 'nswe'})]})
    ]})])
    style.configure('Summary.TLabel', font=small, padding=(p(12), p(9)), foreground=c.green)
    for name, font, fg, bg in [
        ('Page', body, c.text, c.bg), ('Title', (family, 17, 'bold'), c.text, c.bg),
        ('Subtitle', small, c.muted, c.bg), ('Section', (family, 11, 'bold'), c.text, c.panel),
        ('Hint', small, c.muted, c.panel), ('Value', ('Consolas', 11), c.accent, c.panel),
        ('Metric', ('Consolas', 13), c.text if dark else '#68567E', c.bg),
        ('Panel', (family, 15, 'bold'), c.text, c.panel),
        ('Tag', ('Consolas', 9), c.accent, c.panel),
        ('Accent', body, c.accent, c.panel),
        ('BrandSlash', body, c.accent if dark else '#9985B9', c.bg),
    ]:
        style.configure(name + '.TLabel', font=font, foreground=fg, background=bg)

    # Keep ttk's native bindings, mnemonic text, disabled states and focus.
    soft = ('#302B3E', '#51465F', c.lavender, c.accent) if dark else (
        '#F7F4FB', '#E5DDEF', c.lavender, '#675183')
    primary = ('#294B3F', '#537D69', '#355F4F', '#B6EFD6') if dark else (
        '#D3EADE', '#BDD9C9', '#C5E2D3', '#295E49')
    stop = ('#432B36', '#865263', '#583542', '#FFC1CE') if dark else (
        '#F5DFE0', '#E7C1C7', '#F0CFD3', '#924A53')
    active = (c.lavender, '#5C4C71' if dark else '#DED4EF', c.hover, c.accent if dark else '#685383')
    switch = (c.lavender, c.accent, c.hover, c.accent) if dark else (c.panel, c.line, c.lavender, c.muted)
    for name, (fill, edge, hover, fg), outside in [
        ('TButton', soft, c.panel),
        ('Primary.TButton', primary, c.bg),
        ('Stop.TButton', stop, c.bg),
        ('Tab.TButton', (c.panel, c.panel, c.hover, c.muted), c.panel),
        ('Active.TButton', active, c.panel),
        ('Theme.TButton', switch, c.bg),
        ('Mute.TCheckbutton', (c.panel, c.line, c.hover, c.muted), c.panel),
    ]:
        item = name + '.surface'
        states = [('disabled', c.field if dark else '#F3F1F5', c.line),
                  ('focus', fill, c.accent), ('pressed', hover, c.accent),
                  ('active', hover, c.accent if dark else '#B9A8D0')]
        if name == 'Mute.TCheckbutton':
            states[:0] = [('selected focus', stop[0], c.accent), ('selected', stop[0], stop[1])]
        element(item, 10, fill, edge, outside, states)
        style.layout(name, [(item, {'sticky': 'nswe', 'children': [
            ('Button.padding', {'sticky': 'nswe', 'children': [('Button.label', {'sticky': 'nswe'})]})
        ]})])
        style.configure(name, padding=(p(13), p(8)), font=bold if name != 'Tab.TButton' else body,
                        width=0, foreground=fg, anchor='center')
        style.map(name, foreground=[('disabled', '#A19AB3' if dark else '#80778D'), ('selected', c.error), ('active', fg)])
    style.configure('Theme.TButton', font=small, padding=(p(10), p(8)))
    style.configure('Compact.TButton', padding=(p(9), p(5)), font=small)
    style.configure('Mute.TCheckbutton', padding=(p(12), p(6)), font=small)
    arrow = tk.PhotoImage(master=root, width=p(26), height=p(14))
    tiles['arrow'] = arrow
    for y in range(p(5)):
        arrow.put(c.muted, to=(p(8)+y, p(5)+y, p(18)-y, p(6)+y))
    style.element_create('Studio.downarrow', 'image', arrow)
    for entry in ('Entry', 'Combobox'):
        name = 'T' + entry
        field = entry + '.rounded'
        element(field, 8, c.field, c.border, c.panel,
                [('invalid', c.field, c.error), ('focus', c.field, c.accent), ('active', c.field, c.accent)])
        children = [(entry + '.padding', {'sticky': 'nswe', 'children': [
            (entry + '.textarea', {'sticky': 'nswe'})]})]
        if entry == 'Combobox':
            children.insert(0, ('Studio.downarrow', {'side': 'right', 'sticky': ''}))
        style.layout(name, [(field, {'sticky': 'nswe', 'children': children})])
        style.configure(name, padding=(p(10), p(8)), arrowcolor=c.muted, arrowsize=p(16),
                        fieldbackground=c.field, background=c.field, borderwidth=0,
                        insertcolor=c.text, bordercolor=c.field, lightcolor=c.field, darkcolor=c.field)
        style.map(name, fieldbackground=[('disabled', c.field), ('readonly', c.field)],
                  background=[('disabled', c.field), ('readonly', c.field)],
                  foreground=[('disabled', c.muted), ('readonly', c.text)],
                  selectbackground=[('!focus', c.field), ('focus', c.accent)],
                  selectforeground=[('!focus', c.text), ('focus', c.panel)])
    style.configure('ComboboxPopdownFrame', background=c.field, bordercolor=c.border)
    for name in ('TCheckbutton', 'TRadiobutton'):
        style.configure(name, background=c.panel, indicatorbackground=c.field, indicatormargin=p(4),
                        indicatorforeground=c.text, bordercolor=c.muted, focuscolor=c.accent)
        style.map(name, background=[('active', c.panel)],
                  foreground=[('disabled', c.muted), ('active', c.accent)],
                  indicatorbackground=[('selected', c.accent if dark else '#DDD1ED'), ('active', c.hover)])
    for direction in ('Horizontal', 'Vertical'):
        name = direction + '.TSeparator'
        style.layout(name, [('Frame.border', {'sticky': 'nswe'})])
        style.configure(name, background=c.line, borderwidth=0, relief='flat')
    style.configure('Horizontal.TProgressbar', background=c.accent, troughcolor=c.bg,
                    bordercolor=c.line, lightcolor=c.accent, darkcolor=c.accent)
    style.configure('Vertical.TScrollbar', arrowsize=p(12), background=c.border if dark else '#D3CBDC',
                    troughcolor=c.bg, bordercolor=c.bg, lightcolor=c.bg, darkcolor=c.bg)


def card(parent, padding=16):
    return ttk.Frame(parent, style='Card.TFrame', padding=px(parent, padding))


def icon(parent, kind):
    size = px(parent, 42)
    surface = tk.Canvas(parent, width=size, height=size, highlightthickness=0, takefocus=False)
    radius = px(parent, 14)
    tiles = {}

    def paint(_=None):
        c = palette(surface)
        dark = c is DARK
        if c not in tiles:
            tiles[c] = _tile(parent, radius, c.lavender if dark else '#E4DCF2',
                             '#51435F' if dark else c.panel, c.bg, size - 2 * radius)
        surface.configure(background=c.bg)
        surface.itemconfigure('base', image=tiles[c])
        surface.itemconfigure('wave', fill=c.accent if dark else '#78639E')

    surface.create_image(size / 2, size / 2, tags='base')
    for n, height in enumerate((10, 19, 26, 19, 10)):
        x = size / 2 + (n - 2) * px(parent, 6)
        half = px(parent, height) / 2
        surface.create_line(x, size / 2 - half, x, size / 2 + half, width=px(parent, 3),
                            tags='wave', capstyle='round')
    paint()
    surface.bind('<<ThemeChanged>>', paint)
    return surface


def theme_icon(parent):
    """Moon for switching to dark mode, sun for switching back."""
    c = palette(parent)
    size = px(parent, 16)
    image = tk.PhotoImage(master=parent, width=size + px(parent, 6), height=size)
    for y in range(size):
        for x in range(size):
            dx = (x + .5) * 16 / size - 8
            dy = (y + .5) * 16 / size - 8
            r2 = dx*dx + dy*dy
            if c is DARK:
                ray = min(abs(dx), abs(dy), abs(abs(dx)-abs(dy))) <= .7
                draw = 6 <= r2 <= 16 or (ray and 29 <= r2 <= 61)
            else:
                draw = r2 <= 45 and (dx-3)**2 + (dy+3)**2 > 32
            if draw:
                image.put(c.accent, (x, y))
    return image


def wrap_label(parent, **options):
    label = ttk.Label(parent, width=1, **options)
    label.bind('<Configure>', lambda e: label.configure(wraplength=max(1, e.width - 4)))
    return label


class DevicePicker(ttk.Combobox):
    """Keep the complete PortAudio label for settings and show the driver first."""

    def load(self, choices, selected):
        from collections import Counter
        labels = []
        self.devices = list(choices)
        for name in choices:
            device, api, index = name.rsplit(' · ', 2)
            labels.append(f"{api.removeprefix('Windows ')}  /  {device}")
        counts = Counter(labels)
        self.configure(values=[f"#{choices[key]}  {label}" if counts[label] > 1 else label
                               for key, label in zip(self.devices, labels)])
        if selected in choices:
            self.current(self.devices.index(selected))
        else:
            self.set('')

    def selected(self):
        index = self.current()
        return self.devices[index] if index >= 0 and hasattr(self, 'devices') else self.get()


class ScrollPane(ttk.Frame):
    """Fit the contents to the viewport width and reveal focused controls."""

    def __init__(self, parent):
        super().__init__(parent, style='Page.TFrame')
        self.canvas = tk.Canvas(self, bg=palette(self).bg, highlightthickness=0, borderwidth=0,
                                width=1, height=1, takefocus=False, yscrollincrement=1)
        self.bind('<<ThemeChanged>>', lambda _: self.canvas.configure(bg=palette(self).bg))
        self.scroll = ttk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.body = ttk.Frame(self.canvas, style='Page.TFrame')
        self.item = self.canvas.create_window(0, 0, window=self.body, anchor='nw')
        self.canvas.bind('<Configure>', self._fit)
        self.body.bind('<Configure>', self._fit)
        top = self.winfo_toplevel()
        top.bind('<MouseWheel>', self.scroll_wheel, add=True)
        top.bind('<FocusIn>', self._focus, add=True)
        top.bind('<Prior>', lambda e: self._page(e, -1), add=True)
        top.bind('<Next>', lambda e: self._page(e, 1), add=True)

    def _fit(self, event):
        if self.canvas.winfo_height() <= 1:
            return
        width, height = self.canvas.winfo_width(), self.body.winfo_reqheight()
        self.canvas.itemconfigure(self.item, width=width)
        self.canvas.configure(scrollregion=(0, 0, width, height))
        if height > self.canvas.winfo_height():
            self.scroll.grid(row=0, column=1, sticky='ns')
        else:
            self.scroll.grid_remove()

    def scroll_wheel(self, event):
        if self.winfo_ismapped() and self.scroll.winfo_ismapped():
            distance = round(-event.delta * px(self, 52) / 120)
            self.canvas.yview_scroll(distance, 'units')

    def _page(self, event, direction):
        if self.winfo_ismapped() and self.scroll.winfo_ismapped():
            self.canvas.yview_scroll(direction, 'pages')

    def _focus(self, event):
        if not str(event.widget).startswith(str(self.body) + '.') or not self.scroll.winfo_ismapped():
            return
        top = event.widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + event.widget.winfo_height() - self.canvas.winfo_height()
        if top < 0 or bottom > 0:
            self.canvas.yview_scroll(top - 6 if top < 0 else bottom + 6, 'units')
