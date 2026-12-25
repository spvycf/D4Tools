"""Flicker-free Win32 capture and UpdateLayeredWindow + GDI+ overlay backend."""
import ctypes as ct
from ctypes import wintypes as wt
import logging

import numpy as np

from settings import (
    CAPTURE_SCHEME_AUTO,
    CAPTURE_SCHEME_DXGI_CPU,
    CAPTURE_SCHEME_DXGI_GPU,
    CAPTURE_SCHEME_GDI,
    CAPTURE_SCHEMES,
    DXGI_CAPTURE_SCHEMES,
)

USER32 = ct.WinDLL("user32", use_last_error=True)
GDI32 = ct.WinDLL("gdi32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
GDIPLUS = ct.WinDLL("gdiplus", use_last_error=True)

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
PIXEL_FORMAT_32BPP_PARGB = 0xE200B

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
OVERLAY_EX_STYLE = (
    WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
)

SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = wt.HWND(-1)
WDA_EXCLUDEFROMCAPTURE = 0x11
ULW_ALPHA = 0x02
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

WM_ERASEBKGND = 0x0014
WM_MOUSEACTIVATE = 0x0021
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
MA_NOACTIVATE = 3
ERROR_CLASS_ALREADY_EXISTS = 1410

UNIT_PIXEL = 2
FONT_STYLE_BOLD = 1
SMOOTHING_ANTI_ALIAS = 4
TEXT_RENDERING_ANTI_ALIAS_GRID_FIT = 4
OVERLAY_CLASS_NAME = "D4ToolsLayeredOverlay"


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class BITMAPINFOHEADER(ct.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BLENDFUNCTION(ct.Structure):
    _fields_ = [
        ("BlendOp", wt.BYTE),
        ("BlendFlags", wt.BYTE),
        ("SourceConstantAlpha", wt.BYTE),
        ("AlphaFormat", wt.BYTE),
    ]


class SIZE(ct.Structure):
    _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]


class PointF(ct.Structure):
    _fields_ = [("X", ct.c_float), ("Y", ct.c_float)]


class RectF(ct.Structure):
    _fields_ = [
        ("X", ct.c_float),
        ("Y", ct.c_float),
        ("Width", ct.c_float),
        ("Height", ct.c_float),
    ]


class GdiplusStartupInput(ct.Structure):
    _fields_ = [
        ("GdiplusVersion", wt.UINT),
        ("DebugEventCallback", ct.c_void_p),
        ("SuppressBackgroundCodecs", wt.BOOL),
        ("SuppressExternalCodecs", wt.BOOL),
    ]


WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ct.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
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
        ("hIconSm", wt.HICON),
    ]


_get_module_handle = _bind(KERNEL32, "GetModuleHandleW", wt.HINSTANCE, wt.LPCWSTR)
_def_window_proc = _bind(
    USER32, "DefWindowProcW", ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
)
_register_class = _bind(USER32, "RegisterClassExW", wt.ATOM, ct.POINTER(WNDCLASSEXW))
_create_window = _bind(
    USER32,
    "CreateWindowExW",
    wt.HWND,
    wt.DWORD,
    wt.LPCWSTR,
    wt.LPCWSTR,
    wt.DWORD,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.HWND,
    wt.HMENU,
    wt.HINSTANCE,
    wt.LPVOID,
)
_destroy_window = _bind(USER32, "DestroyWindow", wt.BOOL, wt.HWND)
_show_window = _bind(USER32, "ShowWindow", wt.BOOL, wt.HWND, ct.c_int)
_set_window_pos = _bind(
    USER32,
    "SetWindowPos",
    wt.BOOL,
    wt.HWND,
    wt.HWND,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.UINT,
)
_set_display_affinity = _bind(
    USER32, "SetWindowDisplayAffinity", wt.BOOL, wt.HWND, wt.DWORD
)
_update_layered_window = _bind(
    USER32,
    "UpdateLayeredWindow",
    wt.BOOL,
    wt.HWND,
    wt.HDC,
    ct.POINTER(wt.POINT),
    ct.POINTER(SIZE),
    wt.HDC,
    ct.POINTER(wt.POINT),
    wt.DWORD,
    ct.POINTER(BLENDFUNCTION),
    wt.DWORD,
)
_get_dc = _bind(USER32, "GetDC", wt.HDC, wt.HWND)
_release_dc = _bind(USER32, "ReleaseDC", ct.c_int, wt.HWND, wt.HDC)
_create_compatible_dc = _bind(GDI32, "CreateCompatibleDC", wt.HDC, wt.HDC)
_delete_dc = _bind(GDI32, "DeleteDC", wt.BOOL, wt.HDC)
_create_dib_section = _bind(
    GDI32,
    "CreateDIBSection",
    wt.HBITMAP,
    wt.HDC,
    ct.POINTER(BITMAPINFOHEADER),
    wt.UINT,
    ct.POINTER(ct.c_void_p),
    wt.HANDLE,
    wt.DWORD,
)
_select_object = _bind(GDI32, "SelectObject", wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
_delete_object = _bind(GDI32, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
_bit_blt = _bind(
    GDI32,
    "BitBlt",
    wt.BOOL,
    wt.HDC,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.HDC,
    ct.c_int,
    ct.c_int,
    wt.DWORD,
)
_gdi_flush = _bind(GDI32, "GdiFlush", wt.BOOL)

_gdip_startup = _bind(
    GDIPLUS,
    "GdiplusStartup",
    ct.c_int,
    ct.POINTER(ct.c_void_p),
    ct.POINTER(GdiplusStartupInput),
    ct.c_void_p,
)
_gdip_shutdown = _bind(GDIPLUS, "GdiplusShutdown", None, ct.c_void_p)
_gdip_bitmap_from_scan0 = _bind(
    GDIPLUS,
    "GdipCreateBitmapFromScan0",
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_graphics_from_image = _bind(
    GDIPLUS,
    "GdipGetImageGraphicsContext",
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_delete_graphics = _bind(GDIPLUS, "GdipDeleteGraphics", ct.c_int, ct.c_void_p)
_gdip_dispose_image = _bind(GDIPLUS, "GdipDisposeImage", ct.c_int, ct.c_void_p)
_gdip_set_smoothing = _bind(GDIPLUS, "GdipSetSmoothingMode", ct.c_int, ct.c_void_p, ct.c_int)
_gdip_set_text_hint = _bind(GDIPLUS, "GdipSetTextRenderingHint", ct.c_int, ct.c_void_p, ct.c_int)
_gdip_clear = _bind(GDIPLUS, "GdipGraphicsClear", ct.c_int, ct.c_void_p, wt.DWORD)
_gdip_create_pen = _bind(
    GDIPLUS, "GdipCreatePen1", ct.c_int, wt.DWORD, ct.c_float, ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_pen = _bind(GDIPLUS, "GdipDeletePen", ct.c_int, ct.c_void_p)
_gdip_create_brush = _bind(
    GDIPLUS, "GdipCreateSolidFill", ct.c_int, wt.DWORD, ct.POINTER(ct.c_void_p)
)
_gdip_delete_brush = _bind(GDIPLUS, "GdipDeleteBrush", ct.c_int, ct.c_void_p)
_gdip_draw_ellipse = _bind(
    GDIPLUS,
    "GdipDrawEllipse",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_fill_ellipse = _bind(
    GDIPLUS,
    "GdipFillEllipse",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_draw_rect = _bind(
    GDIPLUS,
    "GdipDrawRectangle",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_fill_rect = _bind(
    GDIPLUS,
    "GdipFillRectangle",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_draw_polygon = _bind(
    GDIPLUS,
    "GdipDrawPolygon",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.POINTER(PointF),
    ct.c_int,
)
_gdip_create_font_family = _bind(
    GDIPLUS,
    "GdipCreateFontFamilyFromName",
    ct.c_int,
    wt.LPCWSTR,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_generic_sans = _bind(
    GDIPLUS, "GdipGetGenericFontFamilySansSerif", ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_font_family = _bind(GDIPLUS, "GdipDeleteFontFamily", ct.c_int, ct.c_void_p)
_gdip_create_font = _bind(
    GDIPLUS,
    "GdipCreateFont",
    ct.c_int,
    ct.c_void_p,
    ct.c_float,
    ct.c_int,
    ct.c_int,
    ct.POINTER(ct.c_void_p),
)
_gdip_delete_font = _bind(GDIPLUS, "GdipDeleteFont", ct.c_int, ct.c_void_p)
_gdip_generic_typographic = _bind(
    GDIPLUS, "GdipStringFormatGetGenericTypographic", ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_string_format = _bind(GDIPLUS, "GdipDeleteStringFormat", ct.c_int, ct.c_void_p)
_gdip_measure_string = _bind(
    GDIPLUS,
    "GdipMeasureString",
    ct.c_int,
    ct.c_void_p,
    wt.LPCWSTR,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.c_void_p,
)
_gdip_draw_string = _bind(
    GDIPLUS,
    "GdipDrawString",
    ct.c_int,
    ct.c_void_p,
    wt.LPCWSTR,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.c_void_p,
)


def argb(color):
    """Convert a #RRGGBB or #AARRGGBB hex string to a 32-bit ARGB integer."""
    value = int(color[1:], 16)
    return value if len(color) == 9 else (0xFF000000 | value)


class ScreenCapture:
    """Capture desktop client regions, preferring DXGI duplication and falling back to GDI.

    Two buffers swap each grab so the returned frame stays valid until the grab
    after next, without allocating a fresh ``.copy()`` every frame.
    """

    def __init__(self, scheme=CAPTURE_SCHEME_AUTO):
        self._src_dc = None
        self._mem_dc = None
        self._slots = [None, None]  # each: (hbmp, old_bmp, array)
        self._active = 0
        self._size = (0, 0)
        self._dxgi = None
        self.backend = None
        self.active_mode = None
        self.last_error = None
        self.scheme = scheme if scheme in CAPTURE_SCHEMES else CAPTURE_SCHEME_AUTO
        self.fallback_key = None

    def __enter__(self):
        self._open_for_scheme()
        return self

    def apply_scheme(self, scheme):
        """Switch capture scheme on the capture thread."""
        scheme = scheme if scheme in CAPTURE_SCHEMES else CAPTURE_SCHEME_AUTO
        if scheme == self.scheme:
            return
        previous = self.scheme
        self.scheme = scheme
        self._set_fallback(None)
        logging.info("[D4Tools][Capture] 采集方案更新 scheme=%s->%s", previous, scheme)
        self._open_for_scheme()

    def __exit__(self, *_exc):
        self.close()

    def _hdr_convert_for_scheme(self):
        from dxgi_capture import HDR_CONVERT_AUTO, HDR_CONVERT_CPU, HDR_CONVERT_GPU
        if self.scheme == CAPTURE_SCHEME_DXGI_GPU:
            return HDR_CONVERT_GPU
        if self.scheme == CAPTURE_SCHEME_DXGI_CPU:
            return HDR_CONVERT_CPU
        return HDR_CONVERT_AUTO

    def _open_for_scheme(self):
        if self.scheme == CAPTURE_SCHEME_GDI:
            self._close_dxgi()
            if self._open_gdi():
                return
            if self._start_dxgi():
                self._set_fallback("gdi")
            return
        convert = self._hdr_convert_for_scheme()
        if self._dxgi is not None and not self._dxgi.failed:
            self._dxgi.set_hdr_convert(convert)
            previous = self.backend
            self.backend = "dxgi"
            if previous != "dxgi":
                logging.info("[D4Tools][Capture] 采集后端更新 backend=%s->dxgi", previous)
            return
        if self._start_dxgi():
            return
        self._open_gdi()
        if self.scheme != CAPTURE_SCHEME_AUTO:
            self._set_fallback("dxgi")

    def _start_dxgi(self):
        try:
            from dxgi_capture import DxgiCapture
            capture = DxgiCapture(self._hdr_convert_for_scheme())
            if capture.open():
                self._dxgi = capture
                previous = self.backend
                self.backend = "dxgi"
                logging.info("[D4Tools][Capture] 采集后端更新 backend=%s->dxgi", previous)
                return True
            capture.close()
            self.last_error = capture.last_error
            logging.info(
                "[D4Tools][Capture] DXGI 不可用，改用 GDI lastError=%s",
                capture.last_error,
            )
        except Exception:
            logging.exception("[D4Tools][Capture] DXGI 启动失败，改用 GDI")
        self._dxgi = None
        return False

    def _close_dxgi(self):
        if self._dxgi is not None:
            self._dxgi.close()
            self._dxgi = None

    def _set_fallback(self, key):
        if self.fallback_key == key:
            return
        logging.info(
            "[D4Tools][Capture] 采集方案回退更新 fallback=%s->%s scheme=%s",
            self.fallback_key,
            key,
            self.scheme,
        )
        self.fallback_key = key

    def _ensure_gdi(self):
        if self._src_dc and self._mem_dc:
            return True
        self._src_dc = _get_dc(None)
        self._mem_dc = _create_compatible_dc(self._src_dc) if self._src_dc else None
        if not self._src_dc or not self._mem_dc:
            self.last_error = ct.get_last_error() or None
            return False
        return True

    def _open_gdi(self):
        if not self._ensure_gdi():
            return False
        previous = self.backend
        self.backend = "gdi"
        logging.info("[D4Tools][Capture] 采集后端更新 backend=%s->gdi", previous)
        return True

    def _set_active_mode(self, mode):
        if self.active_mode != mode:
            logging.info("[D4Tools][Capture] 当前采集模式更新 mode=%s->%s", self.active_mode, mode)
            self.active_mode = mode

    def _fallback_gdi(self, reason):
        self._close_dxgi()
        logging.info("[D4Tools][Capture] 采集后端回退 reason=%s backend=dxgi->gdi", reason)
        opened = self._open_gdi()
        if opened and self.scheme in DXGI_CAPTURE_SCHEMES and self.scheme != CAPTURE_SCHEME_AUTO:
            self._set_fallback("dxgi")
        return opened

    def _release_slot(self, index):
        slot = self._slots[index]
        if not slot:
            return
        hbmp, old_bmp, _array = slot
        if self._mem_dc and old_bmp:
            _select_object(self._mem_dc, old_bmp)
        if hbmp:
            _delete_object(hbmp)
        self._slots[index] = None

    def _release_dib(self):
        for index in (0, 1):
            self._release_slot(index)
        self._size = (0, 0)
        self._active = 0

    def _make_slot(self, width, height):
        bmi = BITMAPINFOHEADER(
            biSize=ct.sizeof(BITMAPINFOHEADER),
            biWidth=width,
            biHeight=-height,
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )
        bits = ct.c_void_p()
        hbmp = _create_dib_section(self._mem_dc, ct.byref(bmi), DIB_RGB_COLORS, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            return None
        old_bmp = _select_object(self._mem_dc, hbmp)
        buf = (ct.c_uint8 * (width * height * 4)).from_address(bits.value)
        array = np.ctypeslib.as_array(buf).reshape((height, width, 4))
        # Deselect so the other slot can own the DC; grab reselects before BitBlt.
        _select_object(self._mem_dc, old_bmp)
        return hbmp, old_bmp, array

    def _ensure_dib(self, width, height):
        if self._size == (width, height) and all(self._slots):
            return True
        self._release_dib()
        for index in (0, 1):
            slot = self._make_slot(width, height)
            if slot is None:
                self._release_dib()
                return False
            self._slots[index] = slot
        self._size = (width, height)
        self._active = 0
        return True

    def grab(self, left, top, width, height):
        """Capture (left, top, width, height) into a BGRA uint8 ndarray, or None on transient failure."""
        self.last_error = None
        if width <= 0 or height <= 0:
            return None
        if self._dxgi is not None:
            frame = self._grab_dxgi(left, top, width, height)
            if frame is not None:
                return frame
            if self._dxgi is not None:
                return None
        gdi_ready = bool(self._src_dc and self._mem_dc)
        frame = self._grab_gdi(left, top, width, height)
        if frame is not None:
            return frame
        if (
            self.scheme == CAPTURE_SCHEME_GDI
            and self._dxgi is None
            and not gdi_ready
            and self._start_dxgi()
        ):
            self._set_fallback("gdi")
            return self._grab_dxgi(left, top, width, height)
        return None

    def _grab_dxgi(self, left, top, width, height):
        frame = self._dxgi.grab(left, top, width, height)
        if frame is not None:
            self._set_active_mode("dxgi")
            self._sync_convert_fallback()
            return frame
        self.last_error = self._dxgi.last_error
        if self._dxgi.failed and not self._fallback_gdi(self._dxgi.last_error):
            return None
        return None

    def _sync_convert_fallback(self):
        if self.scheme == CAPTURE_SCHEME_DXGI_GPU and self._dxgi.convert_fallback == "gpu":
            self._set_fallback("gpu")
        elif self.scheme == CAPTURE_SCHEME_DXGI_CPU and self._dxgi.convert_fallback == "cpu":
            self._set_fallback("cpu")
        elif self.fallback_key in ("gpu", "cpu") and self._dxgi.convert_fallback is None:
            self._set_fallback(None)

    def _grab_gdi(self, left, top, width, height):
        if not self._ensure_gdi():
            return None
        if not self._ensure_dib(width, height):
            return None
        self._active ^= 1
        hbmp, old_bmp, array = self._slots[self._active]
        _select_object(self._mem_dc, hbmp)
        # Omit CAPTUREBLT so Windows skips layered overlays and does not blink the mouse cursor.
        ok = _bit_blt(self._mem_dc, 0, 0, width, height, self._src_dc, left, top, SRCCOPY)
        if not ok:
            _release_dc(None, self._src_dc)
            self._src_dc = _get_dc(None)
            ct.set_last_error(0)
            ok = bool(self._src_dc) and _bit_blt(
                self._mem_dc, 0, 0, width, height, self._src_dc, left, top, SRCCOPY
            )
            if not ok:
                self.last_error = ct.get_last_error() or None
        _select_object(self._mem_dc, old_bmp)
        if not ok:
            return None
        _gdi_flush()
        self._set_active_mode("gdi")
        return array

    def close(self):
        self._close_dxgi()
        self._release_dib()
        if self._mem_dc:
            _delete_dc(self._mem_dc)
            self._mem_dc = None
        if self._src_dc:
            _release_dc(None, self._src_dc)
            self._src_dc = None
        self.backend = None
        self.active_mode = None


def _overlay_wnd_proc(hwnd, msg, wparam, lparam):
    if msg == WM_NCHITTEST:
        return HTTRANSPARENT
    if msg == WM_ERASEBKGND:
        return 1
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    return _def_window_proc(hwnd, msg, wparam, lparam)


_OVERLAY_WND_PROC = WNDPROC(_overlay_wnd_proc)


class LayeredCanvas:
    """Pure Win32 WS_EX_LAYERED + UpdateLayeredWindow + GDI+ PARGB drawing surface."""

    def __init__(self):
        self._token = ct.c_void_p()
        startup = GdiplusStartupInput(1, None, False, False)
        if _gdip_startup(ct.byref(self._token), ct.byref(startup), None) != 0:
            raise RuntimeError("Failed to initialize GDI+")

        hinst = _get_module_handle(None)
        wc = WNDCLASSEXW(
            cbSize=ct.sizeof(WNDCLASSEXW),
            lpfnWndProc=_OVERLAY_WND_PROC,
            hInstance=hinst,
            lpszClassName=OVERLAY_CLASS_NAME,
        )
        if not _register_class(ct.byref(wc)):
            err = ct.get_last_error()
            if err != ERROR_CLASS_ALREADY_EXISTS:
                raise ct.WinError(err)

        self.handle = _create_window(
            OVERLAY_EX_STYLE,
            OVERLAY_CLASS_NAME,
            "",
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            hinst,
            None,
        )
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        if not _set_display_affinity(self.handle, WDA_EXCLUDEFROMCAPTURE):
            logging.warning(
                "Overlay capture exclusion failed; captured frames may include hint boxes err=%s",
                ct.get_last_error(),
            )

        self._screen_dc = _get_dc(None)
        self._mem_dc = _create_compatible_dc(self._screen_dc)
        self._hbmp = None
        self._old_bmp = None
        self._bitmap = None
        self._graphics = None
        self._surface_size = (0, 0)

        self._font_family = ct.c_void_p()
        if _gdip_create_font_family("Segoe UI", None, ct.byref(self._font_family)) != 0:
            _gdip_generic_sans(ct.byref(self._font_family))
        self._string_format = ct.c_void_p()
        _gdip_generic_typographic(ct.byref(self._string_format))

        self._pens = {}
        self._brushes = {}
        self._fonts = {}
        self._blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._layout_box = RectF(0.0, 0.0, 4096.0, 1024.0)

    def _release_surface(self):
        if self._graphics:
            _gdip_delete_graphics(self._graphics)
            self._graphics = None
        if self._bitmap:
            _gdip_dispose_image(self._bitmap)
            self._bitmap = None
        if self._hbmp:
            if self._mem_dc and self._old_bmp:
                _select_object(self._mem_dc, self._old_bmp)
            _delete_object(self._hbmp)
            self._hbmp = None
            self._old_bmp = None
        self._surface_size = (0, 0)

    def ensure_surface(self, width, height):
        if self._surface_size == (width, height) and self._graphics is not None:
            return
        self._release_surface()
        bmi = BITMAPINFOHEADER(
            biSize=ct.sizeof(BITMAPINFOHEADER),
            biWidth=width,
            biHeight=-height,
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )
        bits = ct.c_void_p()
        hbmp = _create_dib_section(self._mem_dc, ct.byref(bmi), DIB_RGB_COLORS, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise ct.WinError(ct.get_last_error())
        self._hbmp = hbmp
        self._old_bmp = _select_object(self._mem_dc, hbmp)

        bitmap = ct.c_void_p()
        if _gdip_bitmap_from_scan0(width, height, width * 4, PIXEL_FORMAT_32BPP_PARGB, bits, ct.byref(bitmap)) != 0:
            raise RuntimeError("Failed to create GDI+ bitmap")
        graphics = ct.c_void_p()
        if _gdip_graphics_from_image(bitmap, ct.byref(graphics)) != 0:
            _gdip_dispose_image(bitmap)
            raise RuntimeError("Failed to create GDI+ graphics")
        _gdip_set_smoothing(graphics, SMOOTHING_ANTI_ALIAS)
        _gdip_set_text_hint(graphics, TEXT_RENDERING_ANTI_ALIAS_GRID_FIT)
        self._bitmap = bitmap
        self._graphics = graphics
        self._surface_size = (width, height)

    def _pen(self, color, width):
        key = (color, float(width))
        pen = self._pens.get(key)
        if pen is None:
            pen = ct.c_void_p()
            _gdip_create_pen(argb(color), ct.c_float(width), UNIT_PIXEL, ct.byref(pen))
            self._pens[key] = pen
        return pen

    def _brush(self, color):
        brush = self._brushes.get(color)
        if brush is None:
            brush = ct.c_void_p()
            _gdip_create_brush(argb(color), ct.byref(brush))
            self._brushes[color] = brush
        return brush

    def _font(self, size_px):
        size_px = max(6.0, float(size_px))
        font = self._fonts.get(size_px)
        if font is None:
            font = ct.c_void_p()
            _gdip_create_font(self._font_family, ct.c_float(size_px), FONT_STYLE_BOLD, UNIT_PIXEL, ct.byref(font))
            self._fonts[size_px] = font
        return font

    def clear(self):
        if self._graphics is not None:
            _gdip_clear(self._graphics, 0)

    def draw_oval(self, x0, y0, x1, y1, fill="", outline="", width=1):
        w = x1 - x0
        h = y1 - y0
        if fill:
            _gdip_fill_ellipse(self._graphics, self._brush(fill), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if outline:
            _gdip_draw_ellipse(self._graphics, self._pen(outline, width), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))

    def draw_rect(self, x0, y0, x1, y1, fill="", outline="", width=1):
        w = x1 - x0
        h = y1 - y0
        if fill:
            _gdip_fill_rect(self._graphics, self._brush(fill), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if outline:
            _gdip_draw_rect(self._graphics, self._pen(outline, width), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))

    def draw_polygon(self, pts, outline, width=1):
        count = len(pts) // 2
        arr = (PointF * count)(*(PointF(pts[i * 2], pts[i * 2 + 1]) for i in range(count)))
        _gdip_draw_polygon(self._graphics, self._pen(outline, width), arr, count)

    def measure_text(self, text, size_px):
        bounds = RectF()
        _gdip_measure_string(
            self._graphics, text, -1, self._font(size_px),
            ct.byref(self._layout_box), self._string_format, ct.byref(bounds), None, None,
        )
        return bounds.Width, bounds.Height

    def draw_text(self, x, y, text, fill, size_px, anchor="center"):
        font = self._font(size_px)
        if anchor != "nw":
            tw, th = self.measure_text(text, size_px)
            if anchor == "n":
                x -= tw * 0.5
            elif anchor == "w":
                y -= th * 0.5
            else:
                x -= tw * 0.5
                y -= th * 0.5
        pt = RectF(x, y, 0.0, 0.0)
        _gdip_draw_string(self._graphics, text, -1, font, ct.byref(pt), self._string_format, self._brush(fill))

    def present(self, left, top, width, height):
        pt_dst = wt.POINT(left, top)
        sz = SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        ct.set_last_error(0)
        if not _update_layered_window(
            self.handle,
            self._screen_dc,
            ct.byref(pt_dst),
            ct.byref(sz),
            self._mem_dc,
            ct.byref(pt_src),
            0,
            ct.byref(self._blend),
            ULW_ALPHA,
        ):
            raise ct.WinError(ct.get_last_error())

    def show(self):
        _show_window(self.handle, SW_SHOWNA)
        _set_window_pos(self.handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)

    def ensure_topmost(self):
        _set_window_pos(self.handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)

    def hide(self):
        _show_window(self.handle, SW_HIDE)

    def close(self):
        for pen in self._pens.values():
            _gdip_delete_pen(pen)
        self._pens.clear()
        for brush in self._brushes.values():
            _gdip_delete_brush(brush)
        self._brushes.clear()
        for font in self._fonts.values():
            _gdip_delete_font(font)
        self._fonts.clear()
        if self._string_format:
            _gdip_delete_string_format(self._string_format)
            self._string_format = None
        if self._font_family:
            _gdip_delete_font_family(self._font_family)
            self._font_family = None
        self._release_surface()
        if self._mem_dc:
            _delete_dc(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            _release_dc(None, self._screen_dc)
            self._screen_dc = None
        if self.handle:
            _destroy_window(self.handle)
            self.handle = None
        if self._token:
            _gdip_shutdown(self._token)
            self._token = None
