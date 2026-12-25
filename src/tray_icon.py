"""Windows 右下角托盘图标：最小化后从音量附近恢复或关闭软件。"""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import threading

LOGGER = logging.getLogger(__name__)

NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_TRAY_STOP = WM_USER + 21
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_NULL = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
MF_STRING = 0x0000
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
HWND_MESSAGE = wt.HWND(-3)
TRAY_ICON_ID = 1
TRAY_TIP_LIMIT = 127
MENU_SHOW_ID = 1
MENU_QUIT_ID = 2
CLASS_NAME = "D4ToolsTrayWindow"

USER32 = ct.WinDLL("user32", use_last_error=True)
SHELL32 = ct.WinDLL("shell32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)

WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASS(ct.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ct.c_int),
        ("cbWndExtra", ct.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class NOTIFYICONDATA(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", ct.c_byte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


register_class = _bind(USER32, "RegisterClassW", wt.ATOM, ct.POINTER(WNDCLASS))
create_window = _bind(
    USER32, "CreateWindowExW", wt.HWND,
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ct.c_int, ct.c_int, ct.c_int, ct.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
)
destroy_window = _bind(USER32, "DestroyWindow", wt.BOOL, wt.HWND)
def_window_proc = _bind(USER32, "DefWindowProcW", ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
get_message = _bind(USER32, "GetMessageW", wt.BOOL, ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
translate_message = _bind(USER32, "TranslateMessage", wt.BOOL, ct.POINTER(wt.MSG))
dispatch_message = _bind(USER32, "DispatchMessageW", ct.c_ssize_t, ct.POINTER(wt.MSG))
post_message = _bind(USER32, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
post_quit = _bind(USER32, "PostQuitMessage", None, ct.c_int)
load_image = _bind(USER32, "LoadImageW", wt.HANDLE, wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ct.c_int, ct.c_int, wt.UINT)
destroy_icon = _bind(USER32, "DestroyIcon", wt.BOOL, wt.HICON)
create_popup = _bind(USER32, "CreatePopupMenu", wt.HMENU)
append_menu = _bind(USER32, "AppendMenuW", wt.BOOL, wt.HMENU, wt.UINT, ct.c_size_t, wt.LPCWSTR)
track_popup = _bind(USER32, "TrackPopupMenu", wt.BOOL, wt.HMENU, wt.UINT, ct.c_int, ct.c_int, ct.c_int, wt.HWND, wt.LPVOID)
destroy_menu = _bind(USER32, "DestroyMenu", wt.BOOL, wt.HMENU)
set_foreground = _bind(USER32, "SetForegroundWindow", wt.BOOL, wt.HWND)
get_cursor_pos = _bind(USER32, "GetCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
notify_icon = _bind(SHELL32, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ct.POINTER(NOTIFYICONDATA))
module_handle = _bind(KERNEL32, "GetModuleHandleW", wt.HINSTANCE, wt.LPCWSTR)


class TrayIcon:
    """右下角托盘图标。左键恢复窗口，右键弹出显示和关闭。"""

    def __init__(self, icon_path, tip, show_label, quit_label, on_show, on_quit):
        self.icon_path = str(icon_path)
        self.tip = tip
        self.show_label = show_label
        self.quit_label = quit_label
        self.on_show = on_show
        self.on_quit = on_quit
        self.hwnd = None
        self.icon = None
        self.visible = False
        self._wndproc = WNDPROC(self._handle_message)
        self._thread = None
        self._ready = threading.Event()

    def start(self):
        """启动托盘消息线程。"""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="d4tools-tray", daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def show(self):
        """把图标加到右下角托盘。"""
        self.start()
        if not self.hwnd or not self.icon:
            LOGGER.warning("[UI] 托盘图标创建失败，状态未改")
            return False
        if self.visible:
            return True
        if not notify_icon(NIM_ADD, ct.byref(self._icon_data())):
            LOGGER.warning("[UI] 托盘图标显示失败，状态未改 error=%s", ct.get_last_error())
            return False
        self.visible = True
        LOGGER.info("[UI] 控制窗最小化到托盘 trayVisible=False->True")
        return True

    def hide(self):
        """从托盘移除图标。"""
        if not self.visible or not self.hwnd:
            return
        notify_icon(NIM_DELETE, ct.byref(self._icon_data()))
        self.visible = False
        LOGGER.info("[UI] 托盘图标隐藏 trayVisible=True->False")

    def close(self):
        """退出时移除托盘图标并结束消息窗口。"""
        self.hide()
        if self.hwnd:
            post_message(self.hwnd, WM_TRAY_STOP, 0, 0)
            self.hwnd = None
        if self.icon:
            destroy_icon(self.icon)
            self.icon = None

    def _icon_data(self):
        data = NOTIFYICONDATA()
        data.cbSize = ct.sizeof(NOTIFYICONDATA)
        data.hWnd = self.hwnd
        data.uID = TRAY_ICON_ID
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self.icon
        data.szTip = self.tip[:TRAY_TIP_LIMIT]
        return data

    def _run(self):
        instance = module_handle(None)
        window_class = WNDCLASS()
        window_class.lpfnWndProc = self._wndproc
        window_class.hInstance = instance
        window_class.lpszClassName = CLASS_NAME
        register_class(ct.byref(window_class))
        self.hwnd = create_window(
            0, CLASS_NAME, CLASS_NAME, 0, 0, 0, 0, 0,
            HWND_MESSAGE, None, instance, None,
        )
        self.icon = load_image(None, self.icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        self._ready.set()
        if not self.hwnd:
            LOGGER.warning("[UI] 托盘消息窗口创建失败，状态未改")
            return
        message = wt.MSG()
        while get_message(ct.byref(message), None, 0, 0) > 0:
            translate_message(ct.byref(message))
            dispatch_message(ct.byref(message))

    def _handle_message(self, hwnd, message, wparam, lparam):
        if message == WM_TRAY:
            event = int(lparam)
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.on_show()
            elif event == WM_RBUTTONUP:
                self._popup_menu(hwnd)
            return 0
        if message == WM_COMMAND:
            command = int(wparam) & 0xFFFF
            if command == MENU_SHOW_ID:
                self.on_show()
            elif command == MENU_QUIT_ID:
                self.on_quit()
            return 0
        if message == WM_TRAY_STOP:
            destroy_window(hwnd)
            return 0
        if message == WM_DESTROY:
            post_quit(0)
            return 0
        return def_window_proc(hwnd, message, wparam, lparam)

    def _popup_menu(self, hwnd):
        menu = create_popup()
        if not menu:
            return
        append_menu(menu, MF_STRING, MENU_SHOW_ID, self.show_label)
        append_menu(menu, MF_STRING, MENU_QUIT_ID, self.quit_label)
        point = wt.POINT()
        get_cursor_pos(ct.byref(point))
        set_foreground(hwnd)
        command = track_popup(
            menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, point.x, point.y, 0, hwnd, None,
        )
        post_message(hwnd, WM_NULL, 0, 0)
        destroy_menu(menu)
        if command == MENU_SHOW_ID:
            self.on_show()
        elif command == MENU_QUIT_ID:
            self.on_quit()
