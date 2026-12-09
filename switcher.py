"""Right Shift + Left / Right window switcher for Windows (stdlib only).

Hold Right Shift, tap Left/Right to move through open windows in a strip of live
previews, release Right Shift to switch. Right Ctrl + Left/Right switches virtual desktop.

    python switcher.py             run (Ctrl+C to quit; use pythonw for no console)
    python switcher.py --selftest  check layout maths and list detected windows
"""
import ctypes
import math
import queue
import signal
import sys
import threading
import time
import tkinter as tk
import winreg
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32")
dwm = ctypes.WinDLL("dwmapi")


class ThumbProps(ctypes.Structure):  # DWM_THUMBNAIL_PROPERTIES (pack 1 per dwmapi.h)
    _pack_ = 1
    _fields_ = [("dwFlags", wt.DWORD), ("rcDestination", wt.RECT), ("rcSource", wt.RECT),
                ("opacity", ctypes.c_ubyte), ("fVisible", wt.BOOL),
                ("fSourceClientAreaOnly", wt.BOOL)]


EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
for _f in ("IsWindowVisible", "IsIconic", "GetWindowTextLengthW", "SetForegroundWindow"):
    getattr(user32, _f).argtypes = (wt.HWND,)
user32.EnumWindows.argtypes = (EnumProc, wt.LPARAM)
user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
user32.ShowWindow.argtypes = (wt.HWND, ctypes.c_int)
user32.GetWindow.argtypes = user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
user32.GetWindow.restype = user32.GetAncestor.restype = wt.HWND
user32.GetShellWindow.restype = wt.HWND
dwm.DwmGetWindowAttribute.argtypes = (wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
dwm.DwmRegisterThumbnail.argtypes = (wt.HWND, wt.HWND, ctypes.POINTER(ctypes.c_void_p))
dwm.DwmUnregisterThumbnail.argtypes = (ctypes.c_void_p,)
dwm.DwmUpdateThumbnailProperties.argtypes = (ctypes.c_void_p, ctypes.POINTER(ThumbProps))
dwm.DwmQueryThumbnailSourceSize.argtypes = (ctypes.c_void_p, ctypes.POINTER(wt.SIZE))

class BitmapInfo(ctypes.Structure):  # BITMAPINFOHEADER
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


gdi32 = ctypes.WinDLL("gdi32")
_H = ctypes.c_void_p
gdi32.CreateCompatibleDC.restype = gdi32.CreateDIBSection.restype = _H
gdi32.SelectObject.restype = gdi32.CreateSolidBrush.restype = _H
gdi32.CreateCompatibleDC.argtypes = gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = (_H,)
gdi32.CreateDIBSection.argtypes = (_H, _H, wt.UINT, ctypes.POINTER(_H), _H, wt.DWORD)
gdi32.SelectObject.argtypes = (_H, _H)
gdi32.CreateSolidBrush.argtypes = (wt.DWORD,)
user32.FillRect.argtypes = (_H, ctypes.POINTER(wt.RECT), _H)
user32.DrawIconEx.argtypes = (_H, ctypes.c_int, ctypes.c_int, _H, ctypes.c_int, ctypes.c_int,
                              wt.UINT, _H, wt.UINT)
user32.SendMessageTimeoutW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                       ctypes.POINTER(ctypes.c_size_t))
user32.GetClassLongPtrW.restype = _H
user32.GetClassLongPtrW.argtypes = (wt.HWND, ctypes.c_int)

winmm = ctypes.WinDLL("winmm")
shell32 = ctypes.WinDLL("shell32")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
WndProc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WndClass(ctypes.Structure):  # WNDCLASSW
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WndProc), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", _H), ("hIcon", _H), ("hCursor", _H),
                ("hbrBackground", _H), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class NotifyIconData(ctypes.Structure):  # NOTIFYICONDATAW
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", _H), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", _H)]


kernel32.GetModuleHandleW.restype = user32.CreatePopupMenu.restype = _H
kernel32.GetModuleHandleW.argtypes = (wt.LPCWSTR,)
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.RegisterClassW.argtypes = (ctypes.POINTER(WndClass),)
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD) + (ctypes.c_int,) * 4 \
    + (wt.HWND, _H, _H, _H)
user32.AppendMenuW.argtypes = (_H, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
user32.TrackPopupMenu.argtypes = (_H, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, _H)
user32.DestroyMenu.argtypes = (_H,)
shell32.Shell_NotifyIconW.argtypes = (wt.DWORD, ctypes.POINTER(NotifyIconData))
shell32.ExtractIconExW.argtypes = (wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(_H),
                                   ctypes.POINTER(_H), wt.UINT)

TRAY_MSG = 0x8001  # WM_APP + 1
HookProc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.restype = kernel32.CreateMutexW.restype = _H
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HookProc, _H, wt.DWORD)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = (_H, ctypes.c_int, wt.WPARAM, wt.LPARAM)
kernel32.CreateMutexW.argtypes = (_H, wt.BOOL, wt.LPCWSTR)

VK_ALT, VK_LEFT, VK_RIGHT, VK_RSHIFT = 0x12, 0x25, 0x27, 0xA1
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "WindowSwitcher"
EX_TOOLWINDOW, EX_APPWINDOW, EX_NOACTIVATE = 0x80, 0x40000, 0x08000000

BG, CARD, DIM, FG = "#1e1e1e", "#2b2b2b", "#9a9a9a", "#ffffff"


def list_windows():
    """Alt-Tab style window list in Z-order (most recently used first)."""
    shell, out = user32.GetShellWindow(), []

    def visit(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        ex = user32.GetWindowLongW(hwnd, -20)
        cloaked = wt.DWORD()
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if (n and hwnd != shell and user32.IsWindowVisible(hwnd) and not cloaked.value
                and not ex & EX_TOOLWINDOW
                and (ex & EX_APPWINDOW
                     or not (user32.GetWindow(hwnd, 4) or ex & EX_NOACTIVATE))):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            out.append((hwnd, buf.value))
        return True

    user32.EnumWindows(EnumProc(visit), 0)
    return out


def icon_pixels(hwnd, size, bg):
    """The window's icon drawn over colour `bg`, as top-down BGRA bytes (None if no icon)."""
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(hwnd, 0x7F, 1, 0, 2, 100, ctypes.byref(res))  # WM_GETICON big
    hicon = res.value or user32.GetClassLongPtrW(hwnd, -14)  # GCLP_HICON
    if not hicon:
        return None
    bmi, bits = BitmapInfo(40, size, -size, 1, 32), _H()
    dc = gdi32.CreateCompatibleDC(None)
    bmp = gdi32.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    data = None
    if bmp:
        old = gdi32.SelectObject(dc, bmp)
        brush = gdi32.CreateSolidBrush(int(bg[5:7] + bg[3:5] + bg[1:3], 16))
        user32.FillRect(dc, ctypes.byref(wt.RECT(0, 0, size, size)), brush)
        user32.DrawIconEx(dc, 0, 0, hicon, size, size, 0, None, 3)
        data = ctypes.string_at(bits, size * size * 4)
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteObject(brush)
    gdi32.DeleteDC(dc)
    return data


def set_autostart(on):
    """Add/remove this exe in the current user's 'run at sign-in' registry key."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        # "AltArrowSwitcher" is the entry left by releases before the rename; always clear it
        for name in ("AltArrowSwitcher", RUN_NAME):
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        if on:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')


def fit(sw, sh, l, t, r, b):
    """Largest sw:sh rectangle centred inside the box (l, t, r, b)."""
    k = min((r - l) / sw, (b - t) / sh)
    w, h, cx, cy = sw * k, sh * k, (l + r) / 2, (t + b) / 2
    return int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)


def mix(a, b, t):
    """Colour between '#rrggbb' strings a (t=0) and b (t=1)."""
    return "#%02x%02x%02x" % tuple(
        round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t) for i in (1, 3, 5))


def hotkey_thread(q):
    def down(vk):
        return user32.GetAsyncKeyState(vk) & 0x8000

    def on_key(code, wp, lp):
        # Windows hotkeys can't tell Right Shift from Left, so watch the keyboard directly and
        # swallow only Right Shift + Left/Right; Left Shift + arrows still selects text.
        vk, _, flags = ctypes.cast(lp, ctypes.POINTER(wt.DWORD))[0:3]  # KBDLLHOOKSTRUCT
        # Right Ctrl + Left/Right -> Win+Ctrl+arrow, the system's own desktop switch. Ctrl is
        # already held, so only Win and the arrow are sent; skip our own injected arrow (0x10).
        if (code == 0 and wp == 0x100 and vk in (VK_LEFT, VK_RIGHT) and not flags & 0x10
                and down(0xA3) and not (down(0xA2) or down(0x10) or down(VK_ALT))):
            for key, up in ((0x5B, 0), (vk, 1), (vk, 3), (0x5B, 2)):  # 1 = extended key, 2 = up
                user32.keybd_event(key, 0, up, 0)
            return 1
        if (code == 0 and wp == 0x100 and vk in (VK_LEFT, VK_RIGHT) and down(VK_RSHIFT)
                and not (down(0xA0) or down(0x11) or down(VK_ALT))):  # no LShift / Ctrl / Alt
            q.put(-1 if vk == VK_LEFT else 1)
            return 1
        return user32.CallNextHookEx(None, code, wp, lp)

    hook_proc = HookProc(on_key)  # keep alive: Windows holds a pointer to it
    if not user32.SetWindowsHookExW(13, hook_proc, kernel32.GetModuleHandleW(None), 0):
        q.put(None)
        return

    def on_message(hwnd, msg, wp, lp):
        if msg == TRAY_MSG and lp in (0x202, 0x205):  # left / right button up on the tray icon
            menu, pt = user32.CreatePopupMenu(), wt.POINT()
            user32.AppendMenuW(menu, 0, 1, "Quit")
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)  # so the menu closes on an outside click
            if user32.TrackPopupMenu(menu, 0x102, pt.x, pt.y, 0, hwnd, None) == 1:
                shell32.Shell_NotifyIconW(2, ctypes.byref(nid))  # NIM_DELETE
                q.put("quit")
            user32.DestroyMenu(menu)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # the tray icon lives here because it needs this thread's message loop
    # ponytail: icon is not re-added if Explorer restarts; handle "TaskbarCreated" if that matters
    inst, icon = kernel32.GetModuleHandleW(None), _H()
    cls = WndClass(lpfnWndProc=WndProc(on_message), hInstance=inst,
                   lpszClassName="WindowSwitcherTray")
    user32.RegisterClassW(ctypes.byref(cls))
    hwnd = user32.CreateWindowExW(0, cls.lpszClassName, "", 0, 0, 0, 0, 0, None, None, inst, None)
    shell32.ExtractIconExW(sys.executable, 0, None, ctypes.byref(icon), 1)  # the exe's own icon
    nid = NotifyIconData(ctypes.sizeof(NotifyIconData), hwnd, 1, 0x7, TRAY_MSG, icon.value,
                         "Window Switcher (Right Shift + Left / Right)")
    shell32.Shell_NotifyIconW(0, ctypes.byref(nid))  # NIM_ADD

    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:  # also pumps the key hook
        user32.DispatchMessageW(ctypes.byref(msg))


class Switcher:
    def __init__(self):
        self.root = root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        s = root.winfo_fpixels("1i") / 96  # DPI scale
        self.sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        self.cw, self.ph, self.step, self.pad = 280 * s, 170 * s, 310 * s, 6 * s
        self.bh, self.isz = int(300 * s), int(20 * s)
        self.cy, self.gap = self.bh * 0.44, 20 * s
        self.top, self.closing = (sh - self.bh) // 2, False
        self.cv = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.visible, self.cards, self.sel, self.scroll = False, [], 0, 0.0
        self.q = queue.Queue()
        threading.Thread(target=hotkey_thread, args=(self.q,), daemon=True).start()
        self.tick()

    def open(self):
        wins = list_windows()  # taken before we show, so the overlay isn't in it
        if not wins:
            return
        self.root.geometry(f"{self.sw}x2+0+{self.top + self.bh // 2}")  # starts as a thin line
        self.root.deiconify()
        self.root.update_idletasks()
        me = user32.GetAncestor(self.root.winfo_id(), 2)
        user32.SetForegroundWindow(me)  # we own focus, so the final switch is allowed
        self.cards = []
        for hwnd, title in wins:
            card = {"hwnd": hwnd, "thumb": None, "aspect": (16, 9),
                    "rect": self.cv.create_rectangle(0, 0, 0, 0, fill=CARD, width=2),
                    "text": self.cv.create_text(0, 0, font=("Segoe UI", 10), anchor="w",
                                                text=title if len(title) < 33 else title[:31] + "…")}
            px, n = icon_pixels(hwnd, self.isz, BG), self.isz * 4
            if px:
                card["img"] = tk.PhotoImage(width=self.isz, height=self.isz)  # keep a reference
                card["img"].put(" ".join(
                    "{" + " ".join("#%02x%02x%02x" % (px[i + 2], px[i + 1], px[i])
                                   for i in range(row, row + n, 4)) + "}"
                    for row in range(0, len(px), n)))
                card["icon"] = self.cv.create_image(0, 0, image=card["img"])
            thumb = ctypes.c_void_p()
            # ponytail: minimized windows have no live surface, so a text placeholder; icons if wanted
            if user32.IsIconic(hwnd) or dwm.DwmRegisterThumbnail(me, hwnd, ctypes.byref(thumb)):
                card["note"] = self.cv.create_text(0, 0, fill=DIM, font=("Segoe UI", 9),
                                                   text="minimized")
            else:
                size = wt.SIZE()
                dwm.DwmQueryThumbnailSourceSize(thumb, ctypes.byref(size))
                card["thumb"], card["aspect"] = thumb, (max(size.cx, 1), max(size.cy, 1))
            self.cards.append(card)
        self.count = self.cv.create_text(self.sw / 2, self.bh - 16, fill=DIM, font=("Segoe UI", 9))
        self.sel, self.scroll, self.visible, self.closing = 0, 0.0, True, False
        self.reveal, self.h, self.last = 0.0, 0, time.perf_counter()
        winmm.timeBeginPeriod(1)  # 1 ms timers while visible, so frames are evenly paced

    def layout(self):
        e = 1 - (1 - self.reveal) ** 3                # ease-out of the open/close wipe
        h = max(2, int(self.bh * e))
        off = (self.bh - h) // 2                      # the band grows out from its centre line
        if h != self.h:
            self.h = h
            self.root.geometry(f"{self.sw}x{h}+0+{self.top + off}")
        cy, grow = self.cy - off, 0.9 + 0.1 * e       # cards stay put on screen and swell in
        for c_i, c in enumerate(self.cards):
            d = c_i * self.step - self.scroll         # px from screen centre
            k = max(0.0, 1 - abs(d) / self.step)      # 1 when centred, 0 one card away
            k = k * k * (3 - 2 * k)                   # smoothstep: highlight eases in and out
            w, ch = self.cw * (1 + 0.12 * k) * grow, self.ph * (1 + 0.12 * k) * grow
            cx = self.sw / 2 + d
            box = (cx - w / 2, cy - ch / 2, cx + w / 2, cy + ch / 2)
            self.cv.coords(c["rect"], *box)
            self.cv.itemconfigure(c["rect"], outline=mix(CARD, FG, k))
            row = box[3] + self.gap
            if "icon" in c:
                self.cv.coords(c["icon"], box[0] + self.isz / 2, row)
            self.cv.coords(c["text"], box[0] + (self.isz * 1.4 if "icon" in c else 0), row)
            self.cv.itemconfigure(c["text"], fill=mix(DIM, FG, k))
            if "note" in c:
                self.cv.coords(c["note"], cx, cy)
            if c["thumb"]:
                p = self.pad
                dest = fit(*c["aspect"], box[0] + p, box[1] + p, box[2] - p, box[3] - p)
                props = ThumbProps(0x1 | 0x4 | 0x8 | 0x10, wt.RECT(*dest), wt.RECT(),
                                   int((130 + 125 * k) * e), True, False)
                dwm.DwmUpdateThumbnailProperties(c["thumb"], ctypes.byref(props))
        self.cv.coords(self.count, self.sw / 2, self.bh - 16 - off)
        self.cv.itemconfigure(self.count, text=f"{self.sel + 1} / {len(self.cards)}")

    def activate(self):
        hwnd = self.cards[self.sel]["hwnd"]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if not user32.SetForegroundWindow(hwnd):
            # focus-steal guard said no: a synthetic Alt tap lifts it
            user32.keybd_event(VK_ALT, 0, 0, 0)
            user32.SetForegroundWindow(hwnd)
            user32.keybd_event(VK_ALT, 0, 2, 0)

    def hide(self):
        for c in self.cards:
            if c["thumb"]:
                dwm.DwmUnregisterThumbnail(c["thumb"])
        self.cv.delete("all")
        self.root.withdraw()
        winmm.timeEndPeriod(1)
        self.visible, self.closing, self.cards = False, False, []

    def tick(self):
        while not self.q.empty():
            step = self.q.get()
            if step is None:
                print("Could not install the keyboard hook.", file=sys.stderr)
            if step in (None, "quit"):
                return self.root.destroy()
            if self.closing:
                self.hide()  # pressed again mid-close: start over with a fresh list
            if not self.visible:
                self.open()
            if self.visible:
                self.sel = (self.sel + step) % len(self.cards)
        if self.visible:
            now = time.perf_counter()
            dt, self.last = min(now - self.last, 0.05), now
            if not self.closing and not user32.GetAsyncKeyState(VK_RSHIFT) & 0x8000:
                self.activate()  # switch at once; the band wipes shut on top of it
                self.closing = True
            self.reveal = min(1.0, max(0.0, self.reveal + (-dt / 0.11 if self.closing else dt / 0.18)))
            if self.closing and self.reveal == 0:
                self.hide()
            else:
                gap = self.sel * self.step - self.scroll
                # time-based ease-out: same speed whatever the frame rate
                self.scroll += gap if abs(gap) < 0.5 else gap * (1 - math.exp(-dt * 13))
                self.layout()
        self.root.after(8 if self.visible else 40, self.tick)


def selftest():
    assert fit(1600, 900, 0, 0, 200, 200) == (0, 43, 200, 156)
    assert fit(100, 200, 0, 0, 100, 100) == (25, 0, 75, 100)
    assert (mix(BG, FG, 0), mix(BG, FG, 1), mix("#000000", "#ffffff", 0.5)) == (BG, FG, "#808080")
    if ctypes.sizeof(_H) == 8:
        assert ctypes.sizeof(NotifyIconData) == 976  # must match the Win32 layout
    wins = list_windows()
    assert all(title for _, title in wins)
    icons = [icon_pixels(hwnd, 20, BG) for hwnd, _ in wins]
    assert all(len(px) == 20 * 20 * 4 for px in icons if px)
    print(f"ok - {len(wins)} switchable windows, {sum(map(bool, icons))} with icons:")
    for _, title in wins:
        print("  ", title.encode("ascii", "replace").decode())


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # real pixels, so DWM rects line up
    except (AttributeError, OSError):
        pass
    if "--selftest" in sys.argv:
        selftest()
    elif "--uninstall" in sys.argv:
        set_autostart(False)
    else:
        if getattr(sys, "frozen", False):  # only the built exe registers itself, not python.exe
            set_autostart(True)
        kernel32.CreateMutexW(None, False, "WindowSwitcherSingleInstance")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: already running
            sys.exit()
        signal.signal(signal.SIGINT, signal.SIG_DFL)  # let Ctrl+C kill the Tk loop
        Switcher().root.mainloop()
