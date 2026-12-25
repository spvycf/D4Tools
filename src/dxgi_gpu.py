"""GPU scRGB FP16 to BGRA conversion for HDR desktop duplication frames."""
import ctypes as ct
from ctypes import wintypes as wt
import logging

import numpy as np

from dxgi_hdr import (
    SRGB_ENCODE_GAMMA,
    SRGB_ENCODE_OFFSET,
    SRGB_ENCODE_SCALE,
    SRGB_LINEAR_CUTOFF,
    SRGB_LINEAR_SLOPE,
)

COM_RELEASE_INDEX = 2
D3D11_DEVICE_CREATE_BUFFER = 3
D3D11_DEVICE_CREATE_TEXTURE2D = 5
D3D11_DEVICE_CREATE_SHADER_RESOURCE_VIEW = 7
D3D11_DEVICE_CREATE_RENDER_TARGET_VIEW = 9
D3D11_DEVICE_CREATE_VERTEX_SHADER = 12
D3D11_DEVICE_CREATE_PIXEL_SHADER = 15
D3D11_DEVICE_CREATE_RASTERIZER_STATE = 22
D3D11_DEVICE_CREATE_SAMPLER_STATE = 23
D3D11_CONTEXT_PS_SET_SHADER_RESOURCES = 8
D3D11_CONTEXT_PS_SET_SHADER = 9
D3D11_CONTEXT_PS_SET_SAMPLERS = 10
D3D11_CONTEXT_VS_SET_SHADER = 11
D3D11_CONTEXT_DRAW = 13
D3D11_CONTEXT_MAP = 14
D3D11_CONTEXT_UNMAP = 15
D3D11_CONTEXT_PS_SET_CONSTANT_BUFFERS = 16
D3D11_CONTEXT_IA_SET_INPUT_LAYOUT = 17
D3D11_CONTEXT_IA_SET_PRIMITIVE_TOPOLOGY = 24
D3D11_CONTEXT_OM_SET_RENDER_TARGETS = 33
D3D11_CONTEXT_RS_SET_STATE = 43
D3D11_CONTEXT_RS_SET_VIEWPORTS = 44
D3D11_CONTEXT_COPY_SUBRESOURCE_REGION = 46
D3D11_CONTEXT_COPY_RESOURCE = 47
D3D11_BLOB_GET_BUFFER_POINTER = 3
D3D11_BLOB_GET_BUFFER_SIZE = 4
D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_DYNAMIC = 2
D3D11_USAGE_STAGING = 3
D3D11_BIND_CONSTANT_BUFFER = 0x4
D3D11_BIND_SHADER_RESOURCE = 0x8
D3D11_BIND_RENDER_TARGET = 0x20
D3D11_CPU_ACCESS_WRITE = 0x10000
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
D3D11_MAP_WRITE_DISCARD = 4
D3D11_FILL_SOLID = 3
D3D11_CULL_NONE = 1
D3D11_FILTER_MIN_MAG_MIP_POINT = 0
D3D11_TEXTURE_ADDRESS_CLAMP = 3
D3D11_COMPARISON_NEVER = 1
D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST = 4
DXGI_FORMAT_R16G16B16A16_FLOAT = 10
DXGI_FORMAT_B8G8R8A8_UNORM = 87
BGRA_STRIDE = 4
CBUFFER_BYTES = 16
FULLSCREEN_VERTEX_COUNT = 3
SAMPLER_MAX_ANISOTROPY = 1
SAMPLER_MAX_LOD = 3.402823466e38
VIEWPORT_MIN_DEPTH = 0.0
VIEWPORT_MAX_DEPTH = 1.0
SHADER_VS_TARGET = b"vs_4_0"
SHADER_PS_TARGET = b"ps_4_0"
SHADER_VS_ENTRY = b"VSMain"
SHADER_PS_ENTRY = b"PSMain"
D3DCOMPILER_DLL = "d3dcompiler_47"

SHADER_SOURCE = f"""
Texture2D<float4> Src : register(t0);
SamplerState Samp : register(s0);
cbuffer Params : register(b0) {{ float Scale; float3 Pad; }};
struct VSOut {{ float4 pos : SV_Position; float2 uv : TEXCOORD0; }};
VSOut VSMain(uint id : SV_VertexID) {{
    VSOut o;
    float2 uv = float2((id << 1) & 2, id & 2);
    o.uv = uv;
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
    return o;
}}
float3 LinearToSrgb(float3 c) {{
    c = saturate(c);
    float3 lo = {SRGB_LINEAR_SLOPE} * c;
    float3 hi = {SRGB_ENCODE_SCALE} * pow(c, {SRGB_ENCODE_GAMMA}) - {SRGB_ENCODE_OFFSET};
    return lerp(hi, lo, c <= {SRGB_LINEAR_CUTOFF});
}}
float4 PSMain(VSOut i) : SV_Target {{
    float4 src = Src.SampleLevel(Samp, i.uv, 0);
    return float4(LinearToSrgb(src.rgb / Scale), 1.0);
}}
""".encode("ascii")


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


class D3D11_BOX(ct.Structure):
    """D3D11 纹理复制区域。"""

    _fields_ = [
        ("left", wt.UINT),
        ("top", wt.UINT),
        ("front", wt.UINT),
        ("right", wt.UINT),
        ("bottom", wt.UINT),
        ("back", wt.UINT),
    ]


class D3D11_MAPPED_SUBRESOURCE(ct.Structure):
    """D3D11 Map 后的 CPU 可读表面。"""

    _fields_ = [
        ("pData", ct.c_void_p),
        ("RowPitch", wt.UINT),
        ("DepthPitch", wt.UINT),
    ]


class D3D11_BUFFER_DESC(ct.Structure):
    """D3D11 缓冲区描述。"""

    _fields_ = [
        ("ByteWidth", wt.UINT),
        ("Usage", wt.UINT),
        ("BindFlags", wt.UINT),
        ("CPUAccessFlags", wt.UINT),
        ("MiscFlags", wt.UINT),
        ("StructureByteStride", wt.UINT),
    ]


class D3D11_SAMPLER_DESC(ct.Structure):
    """D3D11 采样器描述。"""

    _fields_ = [
        ("Filter", wt.UINT),
        ("AddressU", wt.UINT),
        ("AddressV", wt.UINT),
        ("AddressW", wt.UINT),
        ("MipLODBias", ct.c_float),
        ("MaxAnisotropy", wt.UINT),
        ("ComparisonFunc", wt.UINT),
        ("BorderColor", ct.c_float * 4),
        ("MinLOD", ct.c_float),
        ("MaxLOD", ct.c_float),
    ]


class D3D11_RASTERIZER_DESC(ct.Structure):
    """D3D11 光栅化描述。"""

    _fields_ = [
        ("FillMode", wt.UINT),
        ("CullMode", wt.UINT),
        ("FrontCounterClockwise", wt.BOOL),
        ("DepthBias", wt.INT),
        ("DepthBiasClamp", ct.c_float),
        ("SlopeScaledDepthBias", ct.c_float),
        ("DepthClipEnable", wt.BOOL),
        ("ScissorEnable", wt.BOOL),
        ("MultisampleEnable", wt.BOOL),
        ("AntialiasedLineEnable", wt.BOOL),
    ]


class D3D11_VIEWPORT(ct.Structure):
    """D3D11 视口。"""

    _fields_ = [
        ("TopLeftX", ct.c_float),
        ("TopLeftY", ct.c_float),
        ("Width", ct.c_float),
        ("Height", ct.c_float),
        ("MinDepth", ct.c_float),
        ("MaxDepth", ct.c_float),
    ]


class CBufferData(ct.Structure):
    """像素着色器常量：SDR 白点缩放。"""

    _fields_ = [("Scale", ct.c_float), ("Pad", ct.c_float * 3)]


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


def _copy_mapped_bgra(mapped_ptr, row_pitch, width, height, dest):
    raw = (ct.c_uint8 * (row_pitch * height)).from_address(mapped_ptr)
    plane = np.ctypeslib.as_array(raw).reshape((height, row_pitch))
    dest.reshape((height, width * BGRA_STRIDE))[:] = plane[:, :width * BGRA_STRIDE]


class GpuHdrConverter:
    """Convert an FP16 desktop crop to BGRA on the GPU."""

    def __init__(self):
        self.failed = False
        self.last_error = None
        self._device = None
        self._context = None
        self._compiler = None
        self._vs = None
        self._ps = None
        self._raster = None
        self._sampler = None
        self._cbuffer = None
        self._src = None
        self._dst = None
        self._srv = None
        self._rtv = None
        self._staging = None
        self._size = (0, 0)
        self._scale = None

    def open(self, device, context):
        """Compile shaders and keep the capture device. CPU fallback stays available."""
        self.close()
        self.failed = False
        self.last_error = None
        self._device = device
        self._context = context
        try:
            self._compiler = ct.WinDLL(D3DCOMPILER_DLL, use_last_error=True)
            self._compiler.D3DCompile.restype = ct.c_long
            self._compiler.D3DCompile.argtypes = (
                ct.c_void_p,
                ct.c_size_t,
                ct.c_char_p,
                ct.c_void_p,
                ct.c_void_p,
                ct.c_char_p,
                ct.c_char_p,
                wt.UINT,
                wt.UINT,
                ct.POINTER(ct.c_void_p),
                ct.POINTER(ct.c_void_p),
            )
            if not self._create_pipeline():
                self._mark_failed(self.last_error or "GPU pipeline unavailable")
                return False
            logging.info("[D4Tools][Capture] HDR GPU 转换更新 enabled=False->True")
            return True
        except Exception as exc:
            self.last_error = str(exc)
            logging.exception("[D4Tools][Capture] HDR GPU 转换初始化失败")
            self._mark_failed(self.last_error)
            return False

    def convert(self, texture, src_x, src_y, width, height, scale, dest):
        """Write a BGRA crop into dest. Return False so the caller can use the CPU path."""
        if self.failed or not self._device or width <= 0 or height <= 0:
            return False
        try:
            if not self._ensure_targets(width, height):
                self._mark_failed(self.last_error or "GPU targets unavailable")
                return False
            if not self._update_scale(scale):
                self._mark_failed(self.last_error or "GPU scale update failed")
                return False
            box = D3D11_BOX(src_x, src_y, 0, src_x + width, src_y + height, 1)
            self._copy_region(self._src, texture, box)
            self._draw(width, height)
            _com_call(
                self._context,
                D3D11_CONTEXT_COPY_RESOURCE,
                None,
                (ct.c_void_p, ct.c_void_p),
                self._staging,
                self._dst,
            )
            if not self._read_staging(width, height, dest):
                self._mark_failed(self.last_error or "GPU readback failed")
                return False
            return True
        except Exception as exc:
            self.last_error = str(exc)
            logging.exception("[D4Tools][Capture] HDR GPU 转换异常")
            self._mark_failed(self.last_error)
            return False

    def close(self):
        self._release_targets()
        for attr in ("_vs", "_ps", "_raster", "_sampler", "_cbuffer"):
            obj = getattr(self, attr)
            if obj:
                _release(obj)
                setattr(self, attr, None)
        self._device = None
        self._context = None
        self._compiler = None
        self._scale = None

    def _create_pipeline(self):
        vs_blob = self._compile(SHADER_VS_ENTRY, SHADER_VS_TARGET)
        ps_blob = self._compile(SHADER_PS_ENTRY, SHADER_PS_TARGET)
        if not vs_blob or not ps_blob:
            return False
        try:
            if not self._create_shader(vs_blob, D3D11_DEVICE_CREATE_VERTEX_SHADER, "_vs"):
                return False
            if not self._create_shader(ps_blob, D3D11_DEVICE_CREATE_PIXEL_SHADER, "_ps"):
                return False
        finally:
            _release(vs_blob)
            _release(ps_blob)
        return self._create_rasterizer() and self._create_sampler() and self._create_cbuffer()

    def _compile(self, entry, target):
        code = ct.c_void_p()
        errors = ct.c_void_p()
        hr = self._compiler.D3DCompile(
            ct.cast(ct.c_char_p(SHADER_SOURCE), ct.c_void_p),
            len(SHADER_SOURCE),
            None,
            None,
            None,
            entry,
            target,
            0,
            0,
            ct.byref(code),
            ct.byref(errors),
        )
        if errors.value:
            _release(errors.value)
        if _failed(hr) or not code.value:
            self.last_error = f"D3DCompile {entry!r} failed"
            if code.value:
                _release(code.value)
            return None
        return code.value

    def _create_shader(self, blob, method, attr):
        pointer = _com_call(blob, D3D11_BLOB_GET_BUFFER_POINTER, ct.c_void_p, ())
        size = _com_call(blob, D3D11_BLOB_GET_BUFFER_SIZE, ct.c_size_t, ())
        shader = ct.c_void_p()
        hr = _com_call(
            self._device,
            method,
            ct.c_long,
            (ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.POINTER(ct.c_void_p)),
            pointer,
            size,
            None,
            ct.byref(shader),
        )
        if _failed(hr) or not shader.value:
            self.last_error = f"create shader {attr} failed"
            return False
        setattr(self, attr, shader.value)
        return True

    def _create_rasterizer(self):
        desc = D3D11_RASTERIZER_DESC()
        desc.FillMode = D3D11_FILL_SOLID
        desc.CullMode = D3D11_CULL_NONE
        desc.DepthClipEnable = True
        raster = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_RASTERIZER_STATE,
            ct.c_long,
            (ct.POINTER(D3D11_RASTERIZER_DESC), ct.POINTER(ct.c_void_p)),
            ct.byref(desc),
            ct.byref(raster),
        )
        if _failed(hr) or not raster.value:
            self.last_error = "CreateRasterizerState failed"
            return False
        self._raster = raster.value
        return True

    def _create_sampler(self):
        desc = D3D11_SAMPLER_DESC()
        desc.Filter = D3D11_FILTER_MIN_MAG_MIP_POINT
        desc.AddressU = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.AddressV = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.MaxAnisotropy = SAMPLER_MAX_ANISOTROPY
        desc.ComparisonFunc = D3D11_COMPARISON_NEVER
        desc.MaxLOD = SAMPLER_MAX_LOD
        sampler = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_SAMPLER_STATE,
            ct.c_long,
            (ct.POINTER(D3D11_SAMPLER_DESC), ct.POINTER(ct.c_void_p)),
            ct.byref(desc),
            ct.byref(sampler),
        )
        if _failed(hr) or not sampler.value:
            self.last_error = "CreateSamplerState failed"
            return False
        self._sampler = sampler.value
        return True

    def _create_cbuffer(self):
        desc = D3D11_BUFFER_DESC()
        desc.ByteWidth = CBUFFER_BYTES
        desc.Usage = D3D11_USAGE_DYNAMIC
        desc.BindFlags = D3D11_BIND_CONSTANT_BUFFER
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE
        buf = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_BUFFER,
            ct.c_long,
            (ct.POINTER(D3D11_BUFFER_DESC), ct.c_void_p, ct.POINTER(ct.c_void_p)),
            ct.byref(desc),
            None,
            ct.byref(buf),
        )
        if _failed(hr) or not buf.value:
            self.last_error = "CreateBuffer failed"
            return False
        self._cbuffer = buf.value
        return True

    def _ensure_targets(self, width, height):
        if self._src and self._size == (width, height):
            return True
        self._release_targets()
        self._src = self._create_texture(
            width, height, DXGI_FORMAT_R16G16B16A16_FLOAT, D3D11_USAGE_DEFAULT, D3D11_BIND_SHADER_RESOURCE, 0
        )
        self._dst = self._create_texture(
            width, height, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_USAGE_DEFAULT, D3D11_BIND_RENDER_TARGET, 0
        )
        self._staging = self._create_texture(
            width, height, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_USAGE_STAGING, 0, D3D11_CPU_ACCESS_READ
        )
        if not self._src or not self._dst or not self._staging:
            self._release_targets()
            return False
        if not self._create_views():
            self._release_targets()
            return False
        self._size = (width, height)
        return True

    def _create_texture(self, width, height, fmt, usage, bind, cpu):
        desc = D3D11_TEXTURE2D_DESC()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = fmt
        desc.SampleDesc.Count = 1
        desc.Usage = usage
        desc.BindFlags = bind
        desc.CPUAccessFlags = cpu
        texture = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_TEXTURE2D,
            ct.c_long,
            (ct.POINTER(D3D11_TEXTURE2D_DESC), ct.c_void_p, ct.POINTER(ct.c_void_p)),
            ct.byref(desc),
            None,
            ct.byref(texture),
        )
        if _failed(hr) or not texture.value:
            self.last_error = "CreateTexture2D failed"
            return None
        return texture.value

    def _create_views(self):
        srv = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_SHADER_RESOURCE_VIEW,
            ct.c_long,
            (ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_void_p)),
            self._src,
            None,
            ct.byref(srv),
        )
        if _failed(hr) or not srv.value:
            self.last_error = "CreateShaderResourceView failed"
            return False
        rtv = ct.c_void_p()
        hr = _com_call(
            self._device,
            D3D11_DEVICE_CREATE_RENDER_TARGET_VIEW,
            ct.c_long,
            (ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_void_p)),
            self._dst,
            None,
            ct.byref(rtv),
        )
        if _failed(hr) or not rtv.value:
            _release(srv.value)
            self.last_error = "CreateRenderTargetView failed"
            return False
        self._srv = srv.value
        self._rtv = rtv.value
        return True

    def _update_scale(self, scale):
        scale = float(scale)
        if self._scale == scale:
            return True
        mapped = D3D11_MAPPED_SUBRESOURCE()
        hr = _com_call(
            self._context,
            D3D11_CONTEXT_MAP,
            ct.c_long,
            (ct.c_void_p, wt.UINT, wt.UINT, wt.UINT, ct.POINTER(D3D11_MAPPED_SUBRESOURCE)),
            self._cbuffer,
            0,
            D3D11_MAP_WRITE_DISCARD,
            0,
            ct.byref(mapped),
        )
        if _failed(hr) or not mapped.pData:
            self.last_error = "Map constant buffer failed"
            return False
        data = CBufferData.from_address(mapped.pData)
        data.Scale = scale
        _com_call(self._context, D3D11_CONTEXT_UNMAP, None, (ct.c_void_p, wt.UINT), self._cbuffer, 0)
        self._scale = scale
        return True

    def _copy_region(self, dest, src, box):
        _com_call(
            self._context,
            D3D11_CONTEXT_COPY_SUBRESOURCE_REGION,
            None,
            (
                ct.c_void_p,
                wt.UINT,
                wt.UINT,
                wt.UINT,
                wt.UINT,
                ct.c_void_p,
                wt.UINT,
                ct.POINTER(D3D11_BOX),
            ),
            dest,
            0,
            0,
            0,
            0,
            src,
            0,
            ct.byref(box),
        )

    def _draw(self, width, height):
        rtv = ct.c_void_p(self._rtv)
        srv = ct.c_void_p(self._srv)
        sampler = ct.c_void_p(self._sampler)
        cbuffer = ct.c_void_p(self._cbuffer)
        viewport = D3D11_VIEWPORT(0.0, 0.0, float(width), float(height), VIEWPORT_MIN_DEPTH, VIEWPORT_MAX_DEPTH)
        _com_call(
            self._context,
            D3D11_CONTEXT_OM_SET_RENDER_TARGETS,
            None,
            (wt.UINT, ct.POINTER(ct.c_void_p), ct.c_void_p),
            1,
            ct.byref(rtv),
            None,
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_RS_SET_STATE,
            None,
            (ct.c_void_p,),
            self._raster,
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_RS_SET_VIEWPORTS,
            None,
            (wt.UINT, ct.POINTER(D3D11_VIEWPORT)),
            1,
            ct.byref(viewport),
        )
        _com_call(self._context, D3D11_CONTEXT_IA_SET_INPUT_LAYOUT, None, (ct.c_void_p,), None)
        _com_call(
            self._context,
            D3D11_CONTEXT_IA_SET_PRIMITIVE_TOPOLOGY,
            None,
            (wt.UINT,),
            D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST,
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_VS_SET_SHADER,
            None,
            (ct.c_void_p, ct.c_void_p, wt.UINT),
            self._vs,
            None,
            0,
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_PS_SET_SHADER,
            None,
            (ct.c_void_p, ct.c_void_p, wt.UINT),
            self._ps,
            None,
            0,
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_PS_SET_SHADER_RESOURCES,
            None,
            (wt.UINT, wt.UINT, ct.POINTER(ct.c_void_p)),
            0,
            1,
            ct.byref(srv),
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_PS_SET_SAMPLERS,
            None,
            (wt.UINT, wt.UINT, ct.POINTER(ct.c_void_p)),
            0,
            1,
            ct.byref(sampler),
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_PS_SET_CONSTANT_BUFFERS,
            None,
            (wt.UINT, wt.UINT, ct.POINTER(ct.c_void_p)),
            0,
            1,
            ct.byref(cbuffer),
        )
        _com_call(self._context, D3D11_CONTEXT_DRAW, None, (wt.UINT, wt.UINT), FULLSCREEN_VERTEX_COUNT, 0)
        null_srv = ct.c_void_p()
        _com_call(
            self._context,
            D3D11_CONTEXT_PS_SET_SHADER_RESOURCES,
            None,
            (wt.UINT, wt.UINT, ct.POINTER(ct.c_void_p)),
            0,
            1,
            ct.byref(null_srv),
        )
        _com_call(
            self._context,
            D3D11_CONTEXT_OM_SET_RENDER_TARGETS,
            None,
            (wt.UINT, ct.POINTER(ct.c_void_p), ct.c_void_p),
            0,
            None,
            None,
        )

    def _read_staging(self, width, height, dest):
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
            self.last_error = "Map BGRA staging failed"
            return False
        try:
            _copy_mapped_bgra(mapped.pData, mapped.RowPitch, width, height, dest)
            return True
        finally:
            _com_call(self._context, D3D11_CONTEXT_UNMAP, None, (ct.c_void_p, wt.UINT), self._staging, 0)

    def _release_targets(self):
        for attr in ("_srv", "_rtv", "_src", "_dst", "_staging"):
            obj = getattr(self, attr)
            if obj:
                _release(obj)
                setattr(self, attr, None)
        self._size = (0, 0)

    def _mark_failed(self, reason):
        if not self.failed:
            logging.info(
                "[D4Tools][Capture] HDR GPU 转换更新 enabled=%s->False reason=%s",
                bool(self._vs),
                reason,
            )
        self.failed = True
        self.close()
