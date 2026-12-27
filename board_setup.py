"""ESP32 보드 설정: the board's own Wi-Fi, its router and USB mode over the COM port, and firmware installs.

Everything goes through the COM (USB-serial) port: plugging it in is the permission. Each action opens the
port, does its work and closes it again, so a serial monitor can still use the port in between.
"""
from i18n import tr, set_language, saved_language, saved_theme
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import board_link
import firmware_bundle
from bridge_ui import ScrollPane, card, enable_dpi, icon, install_theme, px, size_window, wrap_label

MODES = {'standard': tr('Standard · Windows 호환'), 'apple': tr('Apple · 아이폰 호환 (시험한 갤럭시도)'),
         'adaptive': tr('Adaptive · 피드백 없음 (실험)')}
INSTALL_BAUD = 460800


class SetupWindow:
    def __init__(self, root, probe=True, language=None, theme=None):
        set_language(language or saved_language())
        self.modes = {key: tr(label) for key, label in MODES.items()}
        self.root = root
        self.results = queue.Queue()
        self.busy = False
        self.state = None
        self.ports = {}
        root.title(tr('ESP32 보드 설정'))
        palette = install_theme(root, theme or 'light')
        size_window(root, 720, 780, min_width=530, min_height=440)
        self.gap = px(root, 8)
        margin = px(root, 20)
        root.configure(bg=palette.bg)
        frame = ttk.Frame(root, style='Page.TFrame', padding=(margin, margin, margin, self.gap))
        frame.pack(fill='both', expand=True)
        heading = ttk.Frame(frame, style='Page.TFrame')
        heading.pack(fill='x')
        icon(heading, 'bridge').pack(side='left', padx=(0, self.gap))
        ttk.Label(heading, text=tr('ESP32 보드 설정'), style='Title.TLabel').pack(side='left')
        wrap_label(frame, style='Subtitle.TLabel', text=tr(
            '보드의 COM 포트(USB-시리얼)를 이 PC에 연결하세요. 처음 설정과 펌웨어 설치를 여기서 해요.'
        )).pack(fill='x', pady=(self.gap // 2, self.gap * 2))
        self.build_port(frame)

        # Separate infrequent firmware actions from everyday settings. Keep the
        # selected port and the outcome of every action visible above both tabs.
        style = ttk.Style(root)
        style.configure('Setup.TNotebook', background=palette.bg, bordercolor=palette.bg,
                        lightcolor=palette.bg, darkcolor=palette.bg)
        style.configure('Setup.TNotebook.Tab', padding=(margin, self.gap), background=palette.bg,
                        foreground=palette.muted, bordercolor=palette.line, focuscolor=palette.accent,
                        lightcolor=palette.bg, darkcolor=palette.bg)
        style.map('Setup.TNotebook.Tab', padding=[('selected', (margin, self.gap))],
                  background=[('selected', palette.lavender), ('active', palette.hover)],
                  foreground=[('selected', palette.accent), ('active', palette.text)],
                  bordercolor=[('focus', palette.accent), ('selected', palette.border)])
        tabs = ttk.Notebook(frame, style='Setup.TNotebook')
        tabs.pack(fill='both', expand=True, pady=(self.gap * 2, 0))
        settings, firmware = ScrollPane(tabs), ScrollPane(tabs)
        tabs.add(settings, text='Wi-Fi  ·  USB')
        tabs.add(firmware, text=tr('펌웨어'))
        tabs.enable_traversal()
        self.build_board_wifi(settings.body)
        self.build_router(settings.body)
        self.build_usb(settings.body)
        self.build_firmware(firmware.body)

        self.bundle = self.bundle_error = None
        try:
            self.bundle = firmware_bundle.load()
        except FileNotFoundError:
            self.bundle_error = tr('이 프로그램 옆에 firmware 폴더가 없어요. 받은 펌웨어 폴더를 고르세요.')
        except (OSError, ValueError, KeyError) as error:
            self.bundle_error = str(error)
        self.show()
        if probe:
            self.find_ports()
        root.after(100, self.poll)

    def build_port(self, frame):
        box = card(frame, padding=12)
        box.pack(fill='x')
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text=tr('포트'), style='Section.TLabel').grid(row=0, column=0, sticky='w')
        self.port = ttk.Combobox(box, state='readonly', width=12)
        self.port.grid(row=0, column=1, sticky='ew', padx=self.gap)
        self.port.bind('<<ComboboxSelected>>', self.select_port)
        self.refresh_button = ttk.Button(box, text=tr('다시 찾기'), command=self.find_ports)
        self.refresh_button.grid(row=0, column=2)
        self.read_button = ttk.Button(box, text=tr('읽기'), style='Primary.TButton', command=self.read)
        self.read_button.grid(row=0, column=3, padx=(self.gap, 0))
        self.status = tk.StringVar()
        wrap_label(box, textvariable=self.status).grid(
            row=1, column=0, columnspan=4, sticky='ew', pady=(self.gap, 0))

    def section(self, frame, title):
        box = card(frame, padding=12)
        box.pack(fill='x', pady=(self.gap, 0))
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text=title, style='Section.TLabel').grid(row=0, column=0, columnspan=3, sticky='w')
        return box

    def field(self, box, row, label, variable, **options):
        ttk.Label(box, text=label).grid(row=row, column=0, sticky='w', pady=(self.gap, 0))
        entry = ttk.Entry(box, textvariable=variable, width=10, **options)
        entry.grid(row=row, column=1, sticky='ew', padx=(self.gap, 0), pady=(self.gap, 0))
        return entry

    def build_board_wifi(self, frame):
        box = self.section(frame, tr('보드 자체 Wi-Fi'))
        self.ap_ssid, self.ap_password = tk.StringVar(), tk.StringVar()
        self.field(box, 1, tr('이름'), self.ap_ssid, state='readonly').grid_configure(columnspan=2)
        self.password_entry = self.field(box, 2, tr('비밀번호'), self.ap_password, show='•')
        self.reveal = tk.BooleanVar()
        ttk.Checkbutton(box, text=tr('비밀번호 표시'), variable=self.reveal,
                        command=self.show_password).grid(row=0, column=1, columnspan=2, sticky='e')
        buttons = ttk.Frame(box)
        buttons.grid(row=2, column=2, sticky='e', padx=(self.gap, 0), pady=(self.gap, 0))
        self.copy_button = ttk.Button(buttons, text=tr('복사'), style='Compact.TButton', command=self.copy_password)
        self.copy_button.pack(side='left')
        self.new_button = ttk.Button(buttons, text=tr('무작위'), style='Compact.TButton', command=self.new_password)
        self.new_button.pack(side='left', padx=(self.gap, 0))
        self.ap_button = ttk.Button(buttons, text=tr('저장'), style='Compact.TButton', command=self.save_ap_password)
        self.ap_button.pack(side='left', padx=(self.gap, 0))
        wrap_label(box, style='Hint.TLabel', text=tr(
            '비밀번호는 고쳐서 저장하거나 무작위로 만들 수 있어요 (8~63자, 영문·숫자·기호). 공유기 없이 휴대폰을 이 Wi-Fi에 바로 연결하면 보드 주소는 192.168.4.1이에요.'
        )).grid(row=3, column=0, columnspan=3, sticky='ew', pady=(self.gap, 0))

    def show_password(self):
        self.password_entry.configure(show='' if self.reveal.get() else '•')

    def build_router(self, frame):
        box = self.section(frame, tr('공유기 Wi-Fi (2.4 GHz)'))
        self.wifi_ssid, self.wifi_password = tk.StringVar(), tk.StringVar()
        self.field(box, 1, tr('이름'), self.wifi_ssid)
        self.field(box, 2, tr('비밀번호'), self.wifi_password, show='•')
        self.forget_button = ttk.Button(box, text=tr('지우기'), style='Compact.TButton', command=self.forget_wifi)
        self.forget_button.grid(row=1, column=2, sticky='ew', padx=(self.gap, 0), pady=(self.gap, 0))
        self.wifi_button = ttk.Button(box, text=tr('저장'), style='Compact.TButton', command=self.save_wifi)
        self.wifi_button.grid(row=2, column=2, sticky='ew', padx=(self.gap, 0), pady=(self.gap, 0))
        self.router = tk.StringVar()
        wrap_label(box, textvariable=self.router).grid(
            row=3, column=0, columnspan=2, sticky='ew', pady=(self.gap, 0))
        self.copy_address_button = ttk.Button(box, text=tr('주소 복사'), style='Compact.TButton',
                                              command=self.copy_address)
        self.copy_address_button.grid(row=3, column=2, sticky='ew', padx=(self.gap, 0), pady=(self.gap, 0))

    def build_usb(self, frame):
        box = self.section(frame, tr('USB 모드'))
        self.mode = ttk.Combobox(box, state='readonly', values=list(self.modes.values()), width=14)
        self.mode.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(self.gap, 0))
        self.mode_button = ttk.Button(box, text=tr('저장'), style='Compact.TButton', command=self.save_mode)
        self.mode_button.grid(row=1, column=2, padx=(self.gap, 0), pady=(self.gap, 0))
        self.mode_note = tk.StringVar()
        wrap_label(box, textvariable=self.mode_note, style='Hint.TLabel').grid(
            row=2, column=0, columnspan=3, sticky='ew', pady=(self.gap, 0))

    def build_firmware(self, frame):
        box = self.section(frame, tr('펌웨어'))
        self.versions = tk.StringVar()
        wrap_label(box, textvariable=self.versions).grid(
            row=1, column=0, columnspan=3, sticky='ew', pady=(self.gap, self.gap * 2))
        wrap_label(box, style='Hint.TLabel', text=tr(
            '설치 중에는 소리가 끊깁니다. 보드가 다시 시작될 때까지 케이블을 연결해 두세요.'
        )).grid(row=2, column=0, columnspan=3, sticky='ew')
        self.reset_settings = tk.BooleanVar()
        self.reset_check = ttk.Checkbutton(box, text=tr('설정도 초기화 (새 보드 비밀번호, 공유기·USB 모드 지움)'),
                                          variable=self.reset_settings)
        self.reset_check.grid(row=3, column=0, columnspan=3, sticky='w', pady=self.gap * 2)
        self.folder_button = ttk.Button(box, text=tr('폴더 고르기…'), command=self.pick_folder)
        self.folder_button.grid(row=4, column=1, sticky='e', padx=(0, self.gap))
        self.install_button = ttk.Button(box, text=tr('펌웨어 설치'), style='Primary.TButton', command=self.install)
        self.install_button.grid(row=4, column=2)
        self.progress = ttk.Progressbar(box, maximum=1.0)
        self.progress.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(self.gap * 2, self.gap))
        self.progress_text = tk.StringVar()
        wrap_label(box, textvariable=self.progress_text, style='Hint.TLabel').grid(
            row=6, column=0, columnspan=3, sticky='ew')

    # --- background work: one job at a time, results back on the Tk thread

    def run(self, describe, task, done):
        if self.busy:
            return
        name = self.ports.get(self.port.get())
        if not name:
            self.status.set(tr('COM 포트를 고르세요. 안 보이면 케이블과 USB-시리얼 드라이버를 확인하세요.'))
            return
        self.busy = True
        self.status.set(describe)
        self.show()

        def work():
            try:
                result, error = task(name), None
            except Exception as exc:   # shown in the window
                result, error = None, exc
            self.results.put((done, result, error))
        threading.Thread(target=work, name='board-setup', daemon=True).start()

    def poll(self):
        while True:
            try:
                item = self.results.get_nowait()
            except queue.Empty:
                break
            if item[0] == 'progress':
                self.progress['value'], text = item[1]
                self.progress_text.set(text)
                continue
            done, result, error = item
            self.busy = False
            done(result, error)
            self.show()
        self.root.after(100, self.poll)

    @staticmethod
    def with_link(action):
        def task(name):
            port = board_link.open_port(name)
            try:
                return action(board_link.BoardLink(port))
            finally:
                port.close()
        return task

    # --- actions

    def clear_board(self):
        # A password and reset choice belong only to the previously selected port.
        self.state = None
        for field in (self.ap_ssid, self.ap_password, self.wifi_ssid, self.wifi_password, self.mode):
            field.set('')
        self.reveal.set(False)
        self.show_password()
        self.reset_settings.set(False)
        self.progress['value'] = 0
        self.progress_text.set('')

    def select_port(self, _):
        self.clear_board()
        self.read()

    def find_ports(self):
        try:
            found = board_link.list_ports()
        except Exception as error:
            self.status.set(tr('포트 목록을 못 읽었어요: {v0}', v0=error))
            return
        self.ports = {label: device for device, label, _ in found}
        known = {label for _, label, chip in found if chip}
        self.port['values'] = list(self.ports)
        if self.port.get() not in self.ports:
            self.clear_board()
            self.port.set(next(iter(self.ports), ''))
        self.show()
        if not found:
            self.status.set(tr('COM 포트가 없어요. 보드의 COM 쪽 단자를 데이터 케이블로 연결하세요.'))
        elif self.port.get() in known:
            self.read()
        else:   # an unknown serial device: send it nothing until asked
            self.status.set(tr('보드용 USB-시리얼 칩이 안 보여요. 보드의 COM 단자를 연결하고 다시 찾기를 누르거나, 포트를 골라 읽기를 누르세요.'))

    def read(self, quiet=False):
        def done(state, error):
            if error:
                self.state = None
                self.status.set(tr('{v0}: 보드가 답하지 않아요. 이 펌웨어가 아직 없거나, 다른 프로그램이 포트를 쓰고 있어요. 아래에서 펌웨어를 설치할 수 있어요.', v0=self.port.get()) if not quiet else tr('다시 읽지 못했어요: {v0}', v0=error))
            else:
                self.apply(state)
        self.run(tr('보드를 읽는 중…'), self.with_link(lambda link: link.get()), done)

    def apply(self, state, message=None):
        self.state = state
        self.ap_ssid.set(state.get('ap_ssid', ''))
        self.ap_password.set(state.get('ap_password', ''))
        self.wifi_ssid.set(state.get('wifi_ssid', ''))
        self.wifi_password.set('')
        mode = state.get('usb_mode_saved', state.get('usb_mode'))
        self.mode.set(self.modes.get(mode, ''))
        self.status.set(message or tr('{v0} · 펌웨어 {v1} · 읽기 완료', v0=self.port.get(), v1=state.get('firmware', '?')))

    def show(self):
        s = self.state
        if s and s.get('wifi_connected') and s.get('router_ip'):
            self.router.set(tr('연결됨 · 보드 주소 {v0}  ← PC 앱과 휴대폰 앱에 이 주소를 넣으세요', v0=s['router_ip']))
            self.copy_address_button.grid()
        else:
            self.copy_address_button.grid_remove()
            if s and s.get('wifi_ssid'):
                self.router.set(tr("'{v0}'에 연결 중이거나 연결 실패 · 이름과 비밀번호를 확인하세요", v0=s['wifi_ssid']))
            elif s:
                self.router.set(tr('저장된 공유기가 없어요. 휴대폰을 보드 Wi-Fi에 바로 연결해 쓸 수도 있어요.'))
            else:
                self.router.set('')
        if s and s.get('usb_mode') != s.get('usb_mode_saved'):
            self.mode_note.set(tr('지금은 {v0} · 보드의 USB와 COM 케이블을 모두 뺐다 꽂으면 저장한 모드로 바뀌어요.', v0=MODES.get(s.get('usb_mode'), '?').split(' ·')[0]))
        else:
            self.mode_note.set(tr('소리가 한쪽만 나거나 안 나면 바꿔 보세요. 저장한 뒤 보드의 USB와 COM 케이블을 모두 뺐다 꽂으면 적용돼요.'))
        board = s.get('firmware', '?') if s else tr('확인 안 됨')
        if self.bundle:
            where = tr('이 프로그램에 든 것') if self.bundle.folder == firmware_bundle.default_folder() else self.bundle.folder.name
            self.versions.set(tr('설치할 펌웨어: {v0} ({v1}) · 지금 보드: {v2}', v0=self.bundle.version, v1=where, v2=board))
        else:
            self.versions.set(tr('설치할 펌웨어: 없음 · {v0} · 지금 보드: {v1}', v0=self.bundle_error, v1=board))
        ready = not self.busy and bool(s)
        for button in (self.copy_button, self.copy_address_button, self.ap_button, self.new_button,
                       self.wifi_button, self.forget_button, self.mode_button):
            button.configure(state='normal' if ready else 'disabled')
        self.port.configure(state='disabled' if self.busy else 'readonly')
        for control in (self.refresh_button, self.folder_button, self.reset_check):
            control.configure(state='disabled' if self.busy else 'normal')
        selected = not self.busy and self.port.get() in self.ports
        self.read_button.configure(state='normal' if selected else 'disabled')
        self.install_button.configure(state='normal' if selected and self.bundle else 'disabled')

    def copy_password(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.ap_password.get())
        self.status.set(tr('보드 Wi-Fi 비밀번호를 복사했어요.'))

    def copy_address(self):
        if not self.state or not self.state.get('router_ip'):
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.state['router_ip'])
        self.status.set(tr('보드 주소를 복사했어요.'))

    def changed(self, message):
        def done(state, error):
            if error:
                self.status.set(tr('저장하지 못했어요: {v0}', v0=error))
            else:
                self.apply(state, message)
        return done

    def save_ap_password(self):
        password = self.ap_password.get()
        problem = board_link.ap_password_problem(password)
        if problem:
            self.status.set(tr('보드 Wi-Fi 비밀번호: {v0}', v0=problem))
            return
        if self.state and password == self.state.get('ap_password'):
            self.status.set(tr('보드 Wi-Fi 비밀번호가 그대로예요. 칸에서 고친 뒤 저장하세요.'))
            return
        text = tr('보드 Wi-Fi 비밀번호를 "{v0}"로 바꿀까요?\n보드 Wi-Fi에 바로 연결해 쓰던 휴대폰과 PC는 새 비밀번호로 다시 연결해야 해요.',
                  v0=password if self.reveal.get() else '••••••••')
        if len(password) < 10:
            text += tr('\n\n10자보다 짧으면 근처에서 추측하기 쉬워요.')
        if not messagebox.askyesno(tr('보드 Wi-Fi 비밀번호'), text, parent=self.root):
            return
        self.run(tr('비밀번호를 저장하는 중…'), self.with_link(lambda link: link.set(ap_password=password)),
                 self.changed(tr('비밀번호를 저장했어요. 보드 Wi-Fi에 연결했던 기기는 새 비밀번호로 다시 연결하세요.')))

    def new_password(self):
        if not messagebox.askyesno(tr('무작위 비밀번호'), tr('보드 Wi-Fi 비밀번호를 무작위로 새로 만들까요?\n보드 Wi-Fi에 바로 연결해 쓰던 휴대폰과 PC는 새 비밀번호로 다시 연결해야 해요.'), parent=self.root):
            return
        self.run(tr('새 비밀번호를 만드는 중…'), self.with_link(lambda link: link.new_password()),
                 self.changed(tr('새 비밀번호를 저장했어요. 보드 Wi-Fi에 연결했던 기기는 다시 연결하세요.')))

    def save_wifi(self):
        ssid, password = self.wifi_ssid.get().strip(), self.wifi_password.get()
        if not ssid:
            self.status.set(tr('공유기 이름을 넣으세요.')); return
        if len(ssid.encode()) > 32:
            self.status.set(tr('공유기 이름이 너무 길어요 (32바이트까지).')); return
        if password and not 8 <= len(password) <= 63:
            self.status.set(tr('공유기 비밀번호는 8~63자예요.')); return
        if not password and not messagebox.askyesno(tr('공유기 Wi-Fi'), tr("'{v0}'는 비밀번호 없는 Wi-Fi인가요?", v0=ssid), parent=self.root):
            self.status.set(tr('공유기 비밀번호를 넣고 저장하세요. 보드는 저장된 비밀번호를 보여 주지 않아서 바꿀 때마다 넣어야 해요.'))
            return

        def done(state, error):
            self.changed(tr("'{v0}'를 저장했어요. 연결되면 보드 주소가 나타나요.", v0=ssid))(state, error)
            if not error:
                # Recheck the new address only if this board is still selected.
                port = self.port.get()

                def refresh_address():
                    if self.port.get() == port and self.state:
                        self.read(quiet=True)

                self.root.after(6000, refresh_address)
        self.run(tr('공유기 설정을 저장하는 중…'), self.with_link(lambda link: link.set(wifi_ssid=ssid, wifi_password=password)), done)

    def forget_wifi(self):
        if not messagebox.askyesno(tr('공유기 Wi-Fi'), tr('저장된 공유기를 지울까요? 그다음엔 보드 Wi-Fi에 바로 연결해서 써야 해요.'),
                                   parent=self.root):
            return
        self.run(tr('공유기 설정을 지우는 중…'), self.with_link(lambda link: link.set(wifi_ssid='')),
                 self.changed(tr('공유기 설정을 지웠어요.')))

    def save_mode(self):
        mode = next((key for key, label in self.modes.items() if label == self.mode.get()), None)
        if not mode:
            return
        self.run(tr('USB 모드를 저장하는 중…'), self.with_link(lambda link: link.set(usb_mode=mode)),
                 self.changed(tr('USB 모드를 저장했어요. 보드의 USB와 COM 케이블을 모두 뺐다 꽂으면 적용돼요.')))

    def pick_folder(self):
        folder = filedialog.askdirectory(title=tr('펌웨어 폴더 (manifest.json이 있는 곳)'), parent=self.root)
        if not folder:
            return
        try:
            self.bundle, self.bundle_error = firmware_bundle.load(folder), None
        except (OSError, ValueError, KeyError) as error:
            self.bundle, self.bundle_error = None, f'{folder}: {error}'
        self.show()

    def install(self):
        if not self.bundle:
            return
        name = self.ports.get(self.port.get(), '')
        if 'ESP32-S3' in self.port.get():
            self.status.set(tr('이 포트는 보드의 오디오 USB 쪽이에요. COM(USB-시리얼) 단자를 연결해서 고르세요.'))
            return
        wipe = self.reset_settings.get()
        text = (tr('{v0} 보드에 펌웨어 {v1}를 설치할까요?\n\n설치하는 1분쯤 동안 소리가 끊기고, 끝나면 보드가 다시 시작해요. 그동안 케이블을 빼지 마세요.', v0=name, v1=self.bundle.version))
        if wipe:
            text += tr('\n\n설정도 지워요: 보드 Wi-Fi 비밀번호가 새로 만들어지고 공유기 설정과 USB 모드가 없어져요.')
        if not messagebox.askyesno(tr('펌웨어 설치'), text, parent=self.root):
            return
        bundle = self.bundle

        def task(port_name):
            port = board_link.open_port(port_name)
            try:
                firmware_bundle.install(port, bundle, wipe, baud=INSTALL_BAUD,
                                        progress=lambda f, t: self.results.put(('progress', (f, t))))
            finally:
                port.close()
            # The new firmware boots in a second or two; ask it until it answers.
            deadline = time.monotonic() + 12
            while True:
                time.sleep(1.5)
                try:
                    return self.with_link(lambda link: link.get())(port_name)
                except Exception:
                    if time.monotonic() > deadline:
                        return None

        def done(state, error):
            if error:
                self.progress_text.set('')
                self.status.set(tr('설치하지 못했어요: {v0}\n다시 해 보고, 그래도 안 되면 BOOT를 누른 채 RESET을 눌렀다 떼고 다시 설치를 누르세요.', v0=error))
            elif state:
                self.apply(state, tr('설치 끝 · 펌웨어 {v0}가 돌고 있어요.', v0=state.get('firmware', '?')))
            else:
                self.state = None
                self.status.set(tr('설치는 확인까지 끝났는데 보드가 아직 답하지 않아요. RESET 버튼을 누르거나 케이블을 다시 꽂고 읽기를 누르세요.'))
        self.progress['value'] = 0
        self.run(tr('펌웨어를 설치하는 중…'), task, done)


def main():
    enable_dpi()
    root = tk.Tk()
    language = sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] == '--language' else None
    SetupWindow(root, language=language, theme=saved_theme())
    root.mainloop()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--self-test':
        import json
        from pathlib import Path
        enable_dpi()
        root = tk.Tk(); root.withdraw()
        theme = saved_theme()
        window = SetupWindow(root, probe=False, theme=theme)
        root.update_idletasks()
        report = {'ok': True, 'theme': theme, 'requested_height': root.winfo_reqheight(), 'bundle': bool(window.bundle),
                  'bundle_version': window.bundle.version if window.bundle else None, 'bundle_error': window.bundle_error}
        Path(sys.argv[2]).write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
        root.destroy()
    else:
        main()
