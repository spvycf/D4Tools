"""DXGI Desktop Duplication capture: GPU-side desktop frames cropped to a client rect."""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import sys

import numpy as np

BGRA_STRIDE = 4
COM_RELEASE_INDEX = 2
COM_QUERY_INTERFACE_INDEX = 0
DXGI_FACTORY1_ENUM_ADAPTERS1 = 12
DXGI_ADAPTER_ENUM_OUTPUTS = 7
DXGI_OUTPUT_GET_DESC = 7
DXGI_OUTPUT1_DUPLICATE_OUTPUT = 22
DXGI_DUPLICATION_ACQUIRE_NEXT_FRAME = 8
DXGI_DUPLICATION_RELEASE_FRAME = 14
D3D11_DEVICE_CREATE_TEXTURE2D = 5
D3D11_CONTEXT_MAP = 14
D3D11_CONTEXT_UNMAP = 15
D3D11_CONTEXT_COPY_RESOURCE = 47
D3D11_TEXTURE2D_GET_DESC = 10
D3D_DRIVER_TYPE_UNKNOWN = 0
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
DXGI_FORMAT_B8G8R8A8_UNORM = 87
DXGI_FORMAT_B8G8R8A8_UNORM_SRGB = 91
DXGI_MODE_ROTATION_UNSPECIFIED = 0
DXGI_MODE_ROTATION_IDENTITY = 1
DXGI_ERROR_NOT_FOUND = 0x887A0002
DXGI_ERROR_ACCESS_LOST = 0x887A0026
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027
DXGI_ERROR_INVALID_CALL = 0x887A0001
S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = 0x80010106
COINIT_MULTITHREADED = 0
ACQUIRE_TIMEOUT_MS = 16
FIRST_FRAME_ATTEMPTS = 8
FIRST_FRAME_TIMEOUT_MS = 50
MAX_ADAPTERS = 16
MAX_OUTPUTS = 16
SUPPORTED_FORMATS = frozenset((DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_FORMAT_B8G8R8A8_UNORM_SRGB))
IDENTITY_ROTATIONS = frozenset((DXGI_MODE_ROTATION_UNSPECIFIED, DXGI_MODE_ROTATION_IDENTITY))

IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
IID_IDXGIOutput1 = "00cddea8-939b-4b83-a340-a685226666cc"
IID_ID3D11Texture2D = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"


class GUID(ct.Structure):
    """COM GUID."""

    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ct.c_ubyte * 8),
    ]


class DXGI_SAMPLE_DESC(ct.Structure):
    """DXGI 多重采样描述。"""

    _fields_ = [("Count", wt.UINT), ("Quality", wt.UINT)]


class D3D11_TEXTURE2D_DESC(ct.Structure):
    """D3D11 二维纹理描述。"""

    _fields_ = [
        ("Width", wt.UINT),
        ("Height", wt.UINT),
        ("MipLevels", wt.UINT),
        ("ArraySize", wt.UINT),
        ("Format", wt.UINT),
        ("SampleDesc", DXGI_SAMPLE_DESC),
        ("Usage", wt.UINT),
        ("BindFlags", wt.UINT),
        ("CPUAccessFlags", wt.UINT),
        ("MiscFlags", wt.UINT),
    ]


class D3D11_MAPPED_SUBRESOURCE(ct.Structure):
    """D3D11 Map 后的 CPU 可读表面。"""

    _fields_ = [
        ("pData", ct.c_void_p),
        ("RowPitch", wt.UINT),
        ("DepthPitch", wt.UINT),
    ]


class DXGI_OUTDUPL_POINTER_POSITION(ct.Structure):
    """桌面复制帧中的鼠标位置。"""

    _fields_ = [("Position", wt.POINT), ("Visible", wt.BOOL)]


class DXGI_OUTDUPL_FRAME_INFO(ct.Structure):
    """AcquireNextFrame 返回的帧信息。"""

    _fields_ = [
        ("LastPresentTime", ct.c_longlong),
        ("LastMouseUpdateTime", ct.c_longlong),
        ("AccumulatedFrames", wt.UINT),
        ("RectsCoalesced", wt.BOOL),
        ("ProtectedContentMaskedOut", wt.BOOL),
        ("PointerPosition", DXGI_OUTDUPL_POINTER_POSITION),
        ("TotalMetadataBufferSize", wt.UINT),
        ("PointerShapeBufferSize", wt.UINT),
    ]


class DXGI_OUTPUT_DESC(ct.Structure):
    """显示器输出描述，含虚拟桌面坐标。"""

    _fields_ = [
        ("DeviceName", wt.WCHAR * 32),
        ("DesktopCoordinates", wt.RECT),
        ("AttachedToDesktop", wt.BOOL),
        ("Rotation", wt.UINT),
        ("Monitor", wt.HMONITOR),
    ]


def _guid(text):
    guid = GUID()
    packed = text.replace("-", "")
    guid.Data1 = int(packed[0:8], 16)
    guid.Data2 = int(packed[8:12], 16)
    guid.Data3 = int(packed[12:16], 16)
    rest = bytes.fromhex(packed[16:32])
    for index, value in enumerate(rest):
        guid.Data4[index] = value
    return guid


def _hr_code(hr):
    return int(hr) & 0xFFFFFFFF


def _failed(hr):
    return int(hr) < 0


def _vtable(obj):
    return ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]


def _com_call(obj, index, restype, argtypes, *args):
    proto = ct.WINFUNCTYPE(restype, ct.c_void_p, *argtypes)
    return proto(_vtable(obj)[index])(obj, *args)


def _release(obj):
    if obj:
        _com_call(obj, COM_RELEASE_INDEX, wt.ULONG, ())


def _query_interface(obj, iid):
    out = ct.c_void_p()
    hr = _com_call(
        obj,
        COM_QUERY_INTERFACE_INDEX,
        ct.c_long,
        (ct.POINTER(GUID), ct.POINTER(ct.c_void_p)),
        ct.byref(iid),
        ct.byref(out),
    )
    if _failed(hr) or not out.value:
        return None
    return out.value


def output_contains_rect(desktop, left, top, width, height):
    """Return True when the capture rect sits fully inside one output."""
    right = left + width
    bottom = top + height
    return (
        left >= desktop.left
        and top >= desktop.top
        and right <= desktop.right
        and bottom <= desktop.bottom
    )


def crop_mapped_bgra(mapped_ptr, row_pitch, desktop_height, src_x, src_y, width, height, dest):
    """Copy a BGRA crop out of a mapped staging texture into dest."""
    raw = (ct.c_uint8 * (row_pitch * desktop_height)).from_address(mapped_ptr)
    plane = np.ctypeslib.as_array(raw).reshape((desktop_height, row_pitch))
    start = src_x * BGRA_STRIDE
    stop = start + width * BGRA_STRIDE
    dest.reshape((height, width * BGRA_STRIDE))[:] = plane[src_y:src_y + height, start:stop]


class DxgiCapture:
    """Capture a desktop rectangle through DXGI Desktop Duplication.

    The duplication object stays on the creating thread. Frames are copied into
    two CPU slots so a returned array remains valid until the grab after next.
    """

    def __init__(self):
        self.last_error = None
        self.failed = False
        self._opened = False
        self._com_ready = False
        self._factory = None
        self._adapter = None
        self._output1 = None
        self._device = None
        self._context = None
        self._duplication = None
        self._staging = None
        self._staging_size = (0, 0, 0)
        self._output_box = None
        self._adapter_index = None
        self._output_index = None
        self._slots = [None, None]
        self._active = 0
        self._size = (0, 0)
        self._last_rect = None
        self._has_frame = False
        self._dxgi = None
        self._d3d11 = None
        self._ole32 = None
        self._iid_factory1 = None
        self._iid_output1 = None
        self._iid_texture2d = None

    def open(self):
        """Load DXGI/D3D11 and create a factory. Duplication starts on the first grab."""
        if sys.platform != "win32":
            self.failed = True
            self.last_error = "DXGI capture requires Windows"
            return False
        try:
            self._bind_libraries()
            self._init_com()
            factory = ct.c_void_p()
            hr = self._dxgi.CreateDXGIFactory1(ct.byref(self._iid_factory1), ct.byref(factory))
            if _failed(hr) or not factory.value:
                self.last_error = _hr_code(hr)
                self.failed = True
                return False
            self._factory = factory.value
            self._opened = True
            return True
        except Exception as exc:
            self.last_error = str(exc)
            self.failed = True
            logging.exception("[D4Tools][Capture] DXGI 初始化失败")
            return False

    def grab(self, left, top, width, height):
        """Return a BGRA crop, or None so the caller can fall back to GDI."""
        self.last_error = None
        if self.failed or not self._opened or width <= 0 or height <= 0:
            return None
        rect = (left, top, width, height)
        try:
            if not self._ensure_output(left, top, width, height):
                return None
            return self._grab_duplicated(rect)
        except Exception as exc:
            self.last_error = str(exc)
            logging.exception("[D4Tools][Capture] DXGI 取帧异常")
            self._mark_failed("exception")
            return None

    def close(self):
        self._release_duplication()
        self._release_device()
        if self._factory:
            _release(self._factory)
            self._factory = None
        self._slots = [None, None]
        self._size = (0, 0)
        self._opened = False
        self._has_frame = False
        self._last_rect = None

    def _bind_libraries(self):
        self._dxgi = ct.WinDLL("dxgi", use_last_error=True)
        self._d3d11 = ct.WinDLL("d3d11", use_last_error=True)
        self._ole32 = ct.WinDLL("ole32", use_last_error=True)
        self._dxgi.CreateDXGIFactory1.restype = ct.c_long
        self._dxgi.CreateDXGIFactory1.argtypes = (ct.POINTER(GUID), ct.POINTER(ct.c_void_p))
        self._d3d11.D3D11CreateDevice.restype = ct.c_long
        self._d3d11.D3D11CreateDevice.argtypes = (
            ct.c_void_p,
            wt.UINT,
            wt.HMODULE,
            wt.UINT,
            ct.c_void_p,
            wt.UINT,
            wt.UINT,
            ct.POINTER(ct.c_void_p),
            ct.POINTER(wt.UINT),
            ct.POINTER(ct.c_void_p),
        )
        self._ole32.CoInitializeEx.restype = ct.c_long
        self._ole32.CoInitializeEx.argtypes = (ct.c_void_p, wt.DWORD)
        self._iid_factory1 = _guid(IID_IDXGIFactory1)
        self._iid_output1 = _guid(IID_IDXGIOutput1)
        self._iid_texture2d = _guid(IID_ID3D11Texture2D)

    def _init_com(self):
        hr = _hr_code(self._ole32.CoInitializeEx(None, COINIT_MULTITHREADED))
        if hr in (S_OK, S_FALSE, RPC_E_CHANGED_MODE):
            self._com_ready = True
            return
        raise OSError(f"CoInitializeEx failed: 0x{hr:08X}")

    def _ensure_output(self, left, top, width, height):
        if self._duplication and self._output_box and output_contains_rect(
            self._output_box, left, top, width, height
        ):
            return True
        found = self._find_output(left, top, width, height)
        if found is None:
            return False
        adapter_index, output_index, desktop = found
        if (
            self._duplication
            and self._adapter_index == adapter_index
            and self._output_index == output_index
        ):
            self._output_box = desktop
            return True
        return self._open_duplication(adapter_index, output_index, desktop)

    def _find_output(self, left, top, width, height):
        for adapter_index in range(MAX_ADAPTERS):
            adapter = ct.c_void_p()
            hr = _com_call(
                self._factory,
                DXGI_FACTORY1_ENUM_ADAPTERS1,
                ct.c_long,
                (wt.UINT, ct.POINTER(ct.c_void_p)),
                adapter_index,
                ct.byref(adapter),
            )
            if _hr_code(hr) == DXGI_ERROR_NOT_FOUND:
                break
            if _failed(hr) or not adapter.value:
                continue
            try:
                match = self._find_output_on_adapter(adapter.value, left, top, width, height)
                if match is not None:
                    output_index, desktop = match
                    return adapter_index, output_index, desktop
            finally:
                _release(adapter.value)
        return None

    def _find_output_on_adapter(self, adapter, left, top, width, height):
        for output_index in range(MAX_OUTPUTS):
            output = ct.c_void_p()
            hr = _com_call(
                adapter,
                DXGI_ADAPTER_ENUM_OUTPUTS,
                ct.c_long,
                (wt.UINT, ct.POINTER(ct.c_void_p)),
                output_index,
                ct.byref(output),
            )
            if _hr_code(hr) == DXGI_ERROR_NOT_FOUND:
                break
            if _failed(hr) or not output.value:
                continue
            try:
                desc = DXGI_OUTPUT_DESC()
                hr = _com_call(
                    output.value,
                    DXGI_OUTPUT_GET_DESC,
                    ct.c_long,
                    (ct.POINTER(DXGI_OUTPUT_DESC),),
                    ct.byref(desc),
                )
                if _failed(hr) or not desc.AttachedToDesktop:
                    continue
                if desc.Rotation not in IDENTITY_ROTATIONS:
                    continue
                if output_contains_rect(desc.DesktopCoordinates, left, top, width, height):
                    box = wt.RECT(
                        desc.DesktopCoordinates.left,
                        desc.DesktopCoordinates.top,
                        desc.DesktopCoordinates.right,
                        desc.DesktopCoordinates.bottom,
                    )
                    return output_index, box
            finally:
                _release(output.value)
        return None

    def _open_duplication(self, adapter_index, output_index, desktop):
        previous = (self._adapter_index, self._output_index)
        self._release_duplication()
        self._release_device()
        adapter = ct.c_void_p()
        hr = _com_call(
            self._factory,
            DXGI_FACTORY1_ENUM_ADAPTERS1,
            ct.c_long,
            (wt.UINT, ct.POINTER(ct.c_void_p)),
            adapter_index,
            ct.byref(adapter),
        )
        if _failed(hr) or not adapter.value:
            self.last_error = _hr_code(hr)
            return False
        output = ct.c_void_p()
        try:
            hr = _com_call(
                adapter.value,
                DXGI_ADAPTER_ENUM_OUTPUTS,
                ct.c_long,
                (wt.UINT, ct.POINTER(ct.c_void_p)),
                output_index,
                ct.byref(output),
            )
            if _failed(hr) or not output.value:
                self.last_error = _hr_code(hr)
                return False
            output1 = _query_interface(output.value, self._iid_output1)
            if not output1:
                self.last_error = "IDXGIOutput1 unavailable"
                return False
            if not self._create_device(adapter.value):
                _release(output1)
                return False
            duplication = ct.c_void_p()
            hr = _com_call(
                output1,
                DXGI_OUTPUT1_DUPLICATE_OUTPUT,
                ct.c_long,
                (ct.c_void_p, ct.POINTER(ct.c_void_p)),
                self._device,
                ct.byref(duplication),
            )
            _release(output1)
            if _failed(hr) or not duplication.value:
                self.last_error = _hr_code(hr)
                self._release_device()
                return False
            self._duplication = duplication.value
            self._adapter_index = adapter_index
            self._output_index = output_index
            self._output_box = desktop
            self._has_frame = False
            self._last_rect = None
            logging.info(
                "[D4Tools][Capture] DXGI 输出绑定 adapter=%s output=%s previous=%s desktop=(%s,%s)-(%s,%s)",
                adapter_index,
                output_index,
                previous,
                desktop.left,
                desktop.top,
                desktop.right,
                desktop.bottom,
            )
            return True
        finally:
            if output.value:
                _release(output.value)
            _release(adapter.value)

    def _create_device(self, adapter):
        device = ct.c_void_p()
        context = ct.c_void_p()
        feature_level = wt.UINT()
        hr = self._d3d11.D3D11CreateDevice(
            adapter,
            D3D_DRIVER_TYPE_UNKNOWN,
            None,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            0,
            D3D11_SDK_VERSION,
            ct.byref(device),
            ct.byref(feature_level),
            ct.byref(context),
        )
        if _failed(hr) or not device.value or not context.value:
            self.last_error = _hr_code(hr)
            if device.value:
                _release(device.value)
            if context.value:
                _release(context.value)
            return False
        self._device = device.value
        self._context = context.value
        return True

    def _grab_duplicated(self, rect):
        left, top, width, height = rect
        timeout = FIRST_FRAME_TIMEOUT_MS if not self._has_frame else ACQUIRE_TIMEOUT_MS
        attempts = FIRST_FRAME_ATTEMPTS if not self._has_frame else 1
        for _ in range(attempts):
            if not self._duplication and not self._ensure_output(left, top, width, height):
                return None
            frame = self._acquire_crop(left, top, width, height, timeout)
            if frame is not None:
                return frame
            if self.failed:
                return None
            if self._has_frame and self._last_rect == rect:
                return self._slots[self._active]
        if self._has_frame and self._last_rect == rect:
            return self._slots[self._active]
        return None

    def _acquire_crop(self, left, top, width, height, timeout_ms):
        if not self._duplication:
            return None
        info = DXGI_OUTDUPL_FRAME_INFO()
        resource = ct.c_void_p()
        hr = _com_call(
            self._duplication,
            DXGI_DUPLICATION_ACQUIRE_NEXT_FRAME,
            ct.c_long,
            (wt.UINT, ct.POINTER(DXGI_OUTDUPL_FRAME_INFO), ct.POINTER(ct.c_void_p)),
            timeout_ms,
            ct.byref(info),
            ct.byref(resource),
        )
        code = _hr_code(hr)
        if code == DXGI_ERROR_WAIT_TIMEOUT:
            return None
        if code in (DXGI_ERROR_ACCESS_LOST, DXGI_ERROR_INVALID_CALL):
            logging.info("[D4Tools][Capture] DXGI 桌面复制失效 hr=0x%08X，准备重建", code)
            self._release_duplication()
            self._has_frame = False
            return None
        if _failed(hr) or not resource.value:
            self.last_error = code
            self._mark_failed(f"AcquireNextFrame 0x{code:08X}")
            return None
        try:
            if info.LastPresentTime == 0 and self._has_frame and self._last_rect == (left, top, width, height):
                return self._slots[self._active]
            copied = self._copy_resource_crop(resource.value, left, top, width, height)
            if copied is None:
                return None
            self._has_frame = True
            self._last_rect = (left, top, width, height)
            return copied
        finally:
            _release(resource.value)
            if self._duplication:
                release_hr = _com_call(self._duplication, DXGI_DUPLICATION_RELEASE_FRAME, ct.c_long, ())
                if _failed(release_hr):
                    logging.info(
                        "[D4Tools][Capture] DXGI ReleaseFrame 失败 hr=0x%08X",
                        _hr_code(release_hr),
                    )

    def _copy_resource_crop(self, resource, left, top, width, height):
        texture = _query_interface(resource, self._iid_texture2d)
        if not texture:
            self.last_error = "ID3D11Texture2D unavailable"
            return None
        try:
            desc = D3D11_TEXTURE2D_DESC()
            _com_call(
                texture,
                D3D11_TEXTURE2D_GET_DESC,
                None,
                (ct.POINTER(D3D11_TEXTURE2D_DESC),),
                ct.byref(desc),
            )
            if desc.Format not in SUPPORTED_FORMATS:
                self.last_error = f"unsupported format {desc.Format}"
                return None
            if not self._ensure_staging(desc.Width, desc.Height, desc.Format):
                return None
            _com_call(
                self._context,
                D3D11_CONTEXT_COPY_RESOURCE,
                None,
                (ct.c_void_p, ct.c_void_p),
                self._staging,
                texture,
            )
            return self._map_crop(desc.Width, desc.Height, left, top, width, height)
        finally:
            _release(texture)

    def _ensure_staging(self, width, height, fmt):
        if self._staging and self._staging_size == (width, height, fmt):
            return True
        if self._staging:
            _release(self._staging)
            self._staging = None
        desc = D3D11_TEXTURE2D_DESC()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = fmt
        desc.SampleDesc.Count = 1
        desc.SampleDesc.Quality = 0
        desc.Usage = D3D11_USAGE_STAGING
        desc.BindFlags = 0
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ
        desc.MiscFlags = 0
        staging = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_TEXTURE2D,
            ct.c_long,
            (ct.POINTER(D3D11_TEXTURE2D_DESC), ct.c_void_p, ct.POINTER(ct.c_void_p)),
            ct.byref(desc),
            None,
            ct.byref(staging),
        )
        if _failed(hr) or not staging.value:
            self.last_error = _hr_code(hr)
            return False
        self._staging = staging.value
        self._staging_size = (width, height, fmt)
        return True

    def _map_crop(self, desk_width, desk_height, left, top, width, height):
        mapped = D3D11_MAPPED_SUBRESOURCE()
        hr = _com_call(
            self._context,
            D3D11_CONTEXT_MAP,
            ct.c_long,
            (ct.c_void_p, wt.UINT, wt.UINT, wt.UINT, ct.POINTER(D3D11_MAPPED_SUBRESOURCE)),
            self._staging,
            0,
            D3D11_MAP_READ,
            0,
            ct.byref(mapped),
        )
        if _failed(hr) or not mapped.pData:
            self.last_error = _hr_code(hr)
            return None
        try:
            src_x = left - self._output_box.left
            src_y = top - self._output_box.top
            if src_x < 0 or src_y < 0 or src_x + width > desk_width or src_y + height > desk_height:
                return None
            slot = self._next_slot(width, height)
            crop_mapped_bgra(mapped.pData, mapped.RowPitch, desk_height, src_x, src_y, width, height, slot)
            return slot
        finally:
            _com_call(
                self._context,
                D3D11_CONTEXT_UNMAP,
                None,
                (ct.c_void_p, wt.UINT),
                self._staging,
                0,
            )

    def _next_slot(self, width, height):
        if self._size != (width, height) or self._slots[0] is None or self._slots[1] is None:
            self._slots = [
                np.empty((height, width, BGRA_STRIDE), dtype=np.uint8),
                np.empty((height, width, BGRA_STRIDE), dtype=np.uint8),
            ]
            self._size = (width, height)
            self._active = 0
        self._active ^= 1
        return self._slots[self._active]

    def _mark_failed(self, reason):
        if not self.failed:
            logging.info("[D4Tools][Capture] DXGI 采集停用 reason=%s，后续回退 GDI", reason)
        self.failed = True
        self._release_duplication()
        self._release_device()

    def _release_duplication(self):
        if self._duplication:
            _release(self._duplication)
            self._duplication = None
        self._output_box = None
        self._adapter_index = None
        self._output_index = None

    def _release_device(self):
        if self._staging:
            _release(self._staging)
            self._staging = None
            self._staging_size = (0, 0, 0)
        if self._context:
            _release(self._context)
            self._context = None
        if self._device:
            _release(self._device)
            self._device = None
