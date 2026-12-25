"""HDR desktop duplication helpers: SDR white level and scRGB to BGRA."""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import sys

import numpy as np

DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020 = 12
SDR_REFERENCE_WHITE_NITS = 80.0
SDR_WHITE_LEVEL_SCALE = 1000.0
SRGB_LINEAR_CUTOFF = 0.0031308
SRGB_LINEAR_SLOPE = 12.92
SRGB_ENCODE_SCALE = 1.055
SRGB_ENCODE_GAMMA = 1.0 / 2.4
SRGB_ENCODE_OFFSET = 0.055
SRGB_MAX_VALUE = 255.0
BGRA_ALPHA = 255
FP16_CHANNELS = 4
FP16_BYTES_PER_PIXEL = 8
FP16_LUT_SIZE = 65536
FP16_LUT_SCALE_DIGITS = 6
_FP16_LUTS = {}
QDC_ONLY_ACTIVE_PATHS = 0x00000002
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL = 11
ERROR_SUCCESS = 0
ERROR_INSUFFICIENT_BUFFER = 122
CCHDEVICENAME = 32
DISPLAYCONFIG_MODE_INFO_SIZE = 64
QUERY_RETRY_LIMIT = 4
MIN_SDR_WHITE_NITS = 1.0


class LUID(ct.Structure):
    """本地唯一标识。"""

    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ct.Structure):
    """DisplayConfig 请求头。"""

    _fields_ = [
        ("type", wt.UINT),
        ("size", wt.UINT),
        ("adapterId", LUID),
        ("id", wt.UINT),
    ]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ct.Structure):
    """显示路径的 source 信息。"""

    _fields_ = [
        ("adapterId", LUID),
        ("id", wt.UINT),
        ("modeInfoIdx", wt.UINT),
        ("statusFlags", wt.UINT),
    ]


class DISPLAYCONFIG_RATIONAL(ct.Structure):
    """刷新率分数。"""

    _fields_ = [("Numerator", wt.UINT), ("Denominator", wt.UINT)]


class DISPLAYCONFIG_PATH_TARGET_INFO(ct.Structure):
    """显示路径的 target 信息。"""

    _fields_ = [
        ("adapterId", LUID),
        ("id", wt.UINT),
        ("modeInfoIdx", wt.UINT),
        ("outputTechnology", wt.UINT),
        ("rotation", wt.UINT),
        ("scaling", wt.UINT),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", wt.UINT),
        ("targetAvailable", wt.BOOL),
        ("statusFlags", wt.UINT),
    ]


class DISPLAYCONFIG_PATH_INFO(ct.Structure):
    """一条活动显示路径。"""

    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wt.UINT),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ct.Structure):
    """GDI 设备名，例如 \\\\.\\DISPLAY1。"""

    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wt.WCHAR * CCHDEVICENAME),
    ]


class DISPLAYCONFIG_SDR_WHITE_LEVEL(ct.Structure):
    """HDR 显示器上的 SDR 白点。"""

    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("SDRWhiteLevel", wt.ULONG),
    ]


def is_hdr_color_space(color_space):
    """Return True when DXGI reports an HDR10/PQ desktop."""
    return int(color_space) == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020


def sdr_white_nits_from_level(sdr_white_level):
    """Convert DISPLAYCONFIG_SDR_WHITE_LEVEL to nits."""
    return float(sdr_white_level) / SDR_WHITE_LEVEL_SCALE * SDR_REFERENCE_WHITE_NITS


def scrgb_sdr_scale(hdr, sdr_white_nits):
    """Return the scRGB divisor that maps SDR white to 1.0."""
    if not hdr:
        return 1.0
    if sdr_white_nits is None or sdr_white_nits < MIN_SDR_WHITE_NITS:
        return None
    return float(sdr_white_nits) / SDR_REFERENCE_WHITE_NITS


def linear_to_srgb(linear):
    """Encode clipped linear RGB in [0, 1] to sRGB."""
    clipped = np.clip(linear, 0.0, 1.0)
    encoded = np.empty_like(clipped)
    low = clipped <= SRGB_LINEAR_CUTOFF
    encoded[low] = clipped[low] * SRGB_LINEAR_SLOPE
    encoded[~low] = SRGB_ENCODE_SCALE * np.power(clipped[~low], SRGB_ENCODE_GAMMA) - SRGB_ENCODE_OFFSET
    return encoded


def fp16_srgb_lut(scale):
    """Return a 8-bit sRGB LUT indexed by FP16 bit patterns."""
    key = round(float(scale), FP16_LUT_SCALE_DIGITS)
    cached = _FP16_LUTS.get(key)
    if cached is not None:
        return cached
    bits = np.arange(FP16_LUT_SIZE, dtype=np.uint16)
    values = bits.view(np.float16).astype(np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        scaled = np.clip(values / float(scale), 0.0, 1.0)
    scaled = np.nan_to_num(scaled, nan=0.0, posinf=1.0, neginf=0.0)
    lut = np.rint(linear_to_srgb(scaled) * SRGB_MAX_VALUE).astype(np.uint8)
    _FP16_LUTS[key] = lut
    return lut


def fp16_scrgb_to_bgra8(rgba, scale, dest):
    """Convert an FP16 scRGB RGBA crop into BGRA uint8."""
    lut = fp16_srgb_lut(scale)
    packed = rgba if rgba.flags["C_CONTIGUOUS"] else np.ascontiguousarray(rgba)
    bits = packed.view(np.uint16)
    dest[:, :, 0] = lut[bits[:, :, 2]]
    dest[:, :, 1] = lut[bits[:, :, 1]]
    dest[:, :, 2] = lut[bits[:, :, 0]]
    dest[:, :, 3] = BGRA_ALPHA
    return dest


def crop_mapped_fp16_to_bgra(mapped_ptr, row_pitch, desktop_width, desktop_height,
                             src_x, src_y, width, height, scale, dest):
    """Crop a mapped FP16 desktop and write an SDR BGRA frame."""
    raw = (ct.c_uint8 * (row_pitch * desktop_height)).from_address(mapped_ptr)
    plane = np.ctypeslib.as_array(raw)
    rgba = np.ndarray(
        shape=(desktop_height, desktop_width, FP16_CHANNELS),
        dtype=np.float16,
        buffer=plane,
        strides=(row_pitch, FP16_BYTES_PER_PIXEL, 2),
    )
    return fp16_scrgb_to_bgra8(rgba[src_y:src_y + height, src_x:src_x + width], scale, dest)


def _user32():
    user32 = ct.WinDLL("user32", use_last_error=True)
    user32.GetDisplayConfigBufferSizes.restype = wt.LONG
    user32.GetDisplayConfigBufferSizes.argtypes = (wt.UINT, ct.POINTER(wt.UINT), ct.POINTER(wt.UINT))
    user32.QueryDisplayConfig.restype = wt.LONG
    user32.QueryDisplayConfig.argtypes = (
        wt.UINT,
        ct.POINTER(wt.UINT),
        ct.POINTER(DISPLAYCONFIG_PATH_INFO),
        ct.POINTER(wt.UINT),
        ct.c_void_p,
        ct.c_void_p,
    )
    user32.DisplayConfigGetDeviceInfo.restype = wt.LONG
    user32.DisplayConfigGetDeviceInfo.argtypes = (ct.POINTER(DISPLAYCONFIG_DEVICE_INFO_HEADER),)
    return user32


def _query_active_paths(user32):
    flags = QDC_ONLY_ACTIVE_PATHS
    for _ in range(QUERY_RETRY_LIMIT):
        path_count = wt.UINT()
        mode_count = wt.UINT()
        status = user32.GetDisplayConfigBufferSizes(flags, ct.byref(path_count), ct.byref(mode_count))
        if status != ERROR_SUCCESS:
            return None
        paths = (DISPLAYCONFIG_PATH_INFO * path_count.value)()
        modes = (ct.c_byte * (mode_count.value * DISPLAYCONFIG_MODE_INFO_SIZE))()
        status = user32.QueryDisplayConfig(
            flags,
            ct.byref(path_count),
            paths,
            ct.byref(mode_count),
            ct.cast(modes, ct.c_void_p),
            None,
        )
        if status == ERROR_INSUFFICIENT_BUFFER:
            continue
        if status != ERROR_SUCCESS:
            return None
        return paths[:path_count.value]
    return None


def _source_device_name(user32, path):
    packet = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
    packet.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
    packet.header.size = ct.sizeof(packet)
    packet.header.adapterId = path.sourceInfo.adapterId
    packet.header.id = path.sourceInfo.id
    status = user32.DisplayConfigGetDeviceInfo(ct.byref(packet.header))
    if status != ERROR_SUCCESS:
        return None
    return packet.viewGdiDeviceName


def _target_sdr_white_nits(user32, path):
    packet = DISPLAYCONFIG_SDR_WHITE_LEVEL()
    packet.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL
    packet.header.size = ct.sizeof(packet)
    packet.header.adapterId = path.targetInfo.adapterId
    packet.header.id = path.targetInfo.id
    status = user32.DisplayConfigGetDeviceInfo(ct.byref(packet.header))
    if status != ERROR_SUCCESS or packet.SDRWhiteLevel == 0:
        return None
    nits = sdr_white_nits_from_level(packet.SDRWhiteLevel)
    if nits < MIN_SDR_WHITE_NITS:
        return None
    return nits


def query_sdr_white_nits(device_name):
    """Return the monitor SDR white level in nits, or None when unavailable."""
    if sys.platform != "win32" or not device_name:
        return None
    try:
        user32 = _user32()
        paths = _query_active_paths(user32)
        if not paths:
            return None
        wanted = str(device_name).upper()
        for path in paths:
            name = _source_device_name(user32, path)
            if name and name.upper() == wanted:
                return _target_sdr_white_nits(user32, path)
        return None
    except Exception:
        logging.exception("[D4Tools][Capture] 读取 SDR 白点失败 device=%s", device_name)
        return None
