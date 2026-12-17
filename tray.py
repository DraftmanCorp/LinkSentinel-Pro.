import os
import ctypes
import ctypes.wintypes as wintypes
import platform
import threading

_IS_WINDOWS = platform.system().lower() == "windows"

if _IS_WINDOWS:
    try:
        from PIL import Image, ImageDraw
        _HAS_PIL = True
    except Exception:
        _HAS_PIL = False
else:
    _HAS_PIL = False

# Costanti Win32
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIM_SETVERSION = 0x00000004

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002
NIIF_ERROR = 0x00000003

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_GRAYED = 0x00000001

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

ID_OPEN_DASHBOARD = 1001
ID_TOGGLE_MONITOR = 1002
ID_START_CONSOLE = 1003
ID_OPEN_LOGS = 1004
ID_EXIT = 1005

BADGE_COLORS = {
    "standby": (130, 145, 165, 255),
    "ok": (46, 204, 113, 255),
    "warn": (243, 156, 18, 255),
    "down": (231, 76, 60, 255),
}

if _IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("hWnd", wintypes.HWND),
            ("uID", ctypes.c_uint32),
            ("uFlags", ctypes.c_uint32),
            ("uCallbackMessage", ctypes.c_uint32),
            ("hIcon", wintypes.HICON),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", ctypes.c_uint32),
            ("dwStateMask", ctypes.c_uint32),
            ("szInfo", ctypes.c_wchar * 256),
            ("uTimeoutOrVersion", ctypes.c_uint32),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", ctypes.c_uint32),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", ctypes.c_uint32),
            ("yHotspot", ctypes.c_uint32),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        ctypes.c_uint32, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_uint32,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, ctypes.c_uint, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, ctypes.c_uint, ctypes.c_uint]
    user32.SetMenuDefaultItem.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p
    ]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    user32.CreateIconIndirect.restype = wintypes.HICON
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = ctypes.c_uint

    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    gdi32.CreateBitmap.restype = wintypes.HBITMAP
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL

    shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint32, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _pil_image_to_hicon(img):
    """Converte un'immagine PIL RGBA in un HICON Win32 in memoria."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    # Win32 CreateBitmap 32bpp vuole BGRA dall'alto verso il basso
    r, g, b, a = rgba.split()
    bgra_bytes = Image.merge("RGBA", (b, g, r, a)).tobytes()

    h_color = gdi32.CreateBitmap(w, h, 1, 32, bgra_bytes)
    mask_bytes = bytes((w * h + 7) // 8)
    h_mask = gdi32.CreateBitmap(w, h, 1, 1, mask_bytes)

    ii = ICONINFO()
    ii.fIcon = True
    ii.xHotspot = 0
    ii.yHotspot = 0
    ii.hbmMask = h_mask
    ii.hbmColor = h_color

    h_icon = user32.CreateIconIndirect(ctypes.byref(ii))
    gdi32.DeleteObject(h_color)
    gdi32.DeleteObject(h_mask)
    return h_icon


def _build_status_icons(ico_path):
    """Genera 4 icone (standby/ok/warn/down) sovrapponendo un badge colorato su app_main.ico."""
    icons = {}
    if _HAS_PIL and ico_path and os.path.exists(ico_path):
        try:
            base = Image.open(ico_path).convert("RGBA").resize((32, 32), Image.LANCZOS)
            for state, color in BADGE_COLORS.items():
                img = base.copy()
                draw = ImageDraw.Draw(img)
                # Bordo scuro + pallino stato in basso a destra
                draw.ellipse((18, 18, 31, 31), fill=(18, 20, 24, 255))
                draw.ellipse((20, 20, 29, 29), fill=color)
                h_icon = _pil_image_to_hicon(img)
                if h_icon:
                    icons[state] = h_icon
        except Exception:
            icons.clear()

    if not icons and ico_path and os.path.exists(ico_path):
        h_fallback = user32.LoadImageW(None, ico_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if h_fallback:
            for state in BADGE_COLORS:
                icons[state] = h_fallback
    return icons


class TrayController:
    """Icona nativa nella barra delle applicazioni di Windows con menu e notifiche."""

    def __init__(
        self,
        ico_path,
        version="1.3.5",
        on_open_dashboard=None,
        on_toggle_monitoring=None,
        on_start_console=None,
        on_open_logs=None,
        on_exit=None,
        is_running_cb=None,
    ):
        self.ico_path = ico_path
        self.version = version
        self.on_open_dashboard = on_open_dashboard
        self.on_toggle_monitoring = on_toggle_monitoring
        self.on_start_console = on_start_console
        self.on_open_logs = on_open_logs
        self.on_exit = on_exit
        self.is_running_cb = is_running_cb

        self._hwnd = None
        self._thread = None
        self._icons = {}
        self._current_state = "standby"
        self._current_tip = f"LinkSentinel Pro v{version} — Standby"
        self._taskbar_created_msg = None
        self._wndproc_ref = None
        self._lock = threading.Lock()
        self._ready_event = threading.Event()
        self._stopped = False

    def start(self):
        if not _IS_WINDOWS:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stopped = False
        self._ready_event.clear()
        self._thread = threading.Thread(target=self._run_message_loop, daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def _run_message_loop(self):
        h_inst = kernel32.GetModuleHandleW(None)
        class_name = "LinkSentinelProTrayClass"
        self._taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")
        self._icons = _build_status_icons(self.ico_path)

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == self._taskbar_created_msg and self._taskbar_created_msg:
                self._add_tray_icon(hwnd)
                return 0
            if msg == WM_TRAYICON:
                if lparam == WM_LBUTTONDBLCLK:
                    self._invoke_async(self.on_open_dashboard)
                elif lparam == WM_RBUTTONUP:
                    self._show_context_menu(hwnd)
                return 0
            if msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == ID_OPEN_DASHBOARD:
                    self._invoke_async(self.on_open_dashboard)
                elif cmd_id == ID_TOGGLE_MONITOR:
                    self._invoke_async(self.on_toggle_monitoring)
                elif cmd_id == ID_START_CONSOLE:
                    self._invoke_async(self.on_start_console)
                elif cmd_id == ID_OPEN_LOGS:
                    self._invoke_async(self.on_open_logs)
                elif cmd_id == ID_EXIT:
                    self._invoke_async(self.on_exit)
                return 0
            if msg == WM_DESTROY:
                self._remove_tray_icon(hwnd)
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = h_inst
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, class_name, "LinkSentinelTray", 0,
            0, 0, 0, 0, None, None, h_inst, None
        )
        self._hwnd = hwnd
        if hwnd:
            self._add_tray_icon(hwnd)
        self._ready_event.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        self._cleanup_icons()

    def _invoke_async(self, fn):
        if callable(fn):
            threading.Thread(target=fn, daemon=True).start()

    def _make_nid(self, hwnd):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        return nid

    def _add_tray_icon(self, hwnd):
        with self._lock:
            nid = self._make_nid(hwnd)
            nid.uFlags = NIF_MESSAGE | NIF_TIP | (NIF_ICON if self._icons else 0)
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self._icons.get(self._current_state) or next(iter(self._icons.values()), None)
            nid.szTip = self._current_tip[:127]
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_tray_icon(self, hwnd):
        nid = self._make_nid(hwnd)
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_context_menu(self, hwnd):
        is_running = bool(self.is_running_cb()) if callable(self.is_running_cb) else False
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return

        user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_DASHBOARD, "Apri Dashboard")
        user32.SetMenuDefaultItem(hmenu, ID_OPEN_DASHBOARD, False)
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)

        toggle_label = "Ferma Monitoraggio" if is_running else "Avvia Monitoraggio"
        user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_MONITOR, toggle_label)
        user32.AppendMenuW(hmenu, MF_STRING, ID_START_CONSOLE, "Avvia con Terminale")
        user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_LOGS, "Apri Cartella Logs")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_EXIT, "Esci (Chiudi Server)")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(hmenu)

    def update_status(self, state, tooltip):
        """Aggiorna icona e tooltip nella tray ('standby' | 'ok' | 'warn' | 'down')."""
        if not _IS_WINDOWS or not self._hwnd or self._stopped:
            return
        with self._lock:
            self._current_state = state if state in BADGE_COLORS else "standby"
            self._current_tip = str(tooltip)[:127]
            nid = self._make_nid(self._hwnd)
            nid.uFlags = NIF_TIP | (NIF_ICON if self._icons else 0)
            nid.hIcon = self._icons.get(self._current_state) or next(iter(self._icons.values()), None)
            nid.szTip = self._current_tip
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def notify(self, title, message, level="info"):
        """Mostra una notifica balloon nativa di Windows."""
        if not _IS_WINDOWS or not self._hwnd or self._stopped:
            return
        with self._lock:
            nid = self._make_nid(self._hwnd)
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = str(title)[:63]
            nid.szInfo = str(message)[:255]
            nid.dwInfoFlags = NIIF_ERROR if level == "error" else (NIIF_WARNING if level == "warn" else NIIF_INFO)
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _cleanup_icons(self):
        seen = set()
        for h_icon in self._icons.values():
            if h_icon and h_icon not in seen:
                seen.add(h_icon)
                try:
                    user32.DestroyIcon(h_icon)
                except Exception:
                    pass
        self._icons.clear()

    def stop(self):
        self._stopped = True
        if _IS_WINDOWS and self._hwnd:
            try:
                user32.PostMessageW(self._hwnd, WM_DESTROY, 0, 0)
            except Exception:
                pass
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=1.5)
            self._hwnd = None
