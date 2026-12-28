"""Live overlay diagnostics and local report export."""
import json
import platform
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from paragon_highlight import paragon_tab_active
from skill_highlight import ability_viewport, skill_tab_active


def sample_diagnostics(state, pixels, error):
    state["tabs"] = None
    if pixels is None:
        state["capture"] = ("failed", error)
        state["errors"]["capture"] = error if error is not None else "No frame"
    elif pixels[::8, ::8, :3].max() <= 5:
        state["capture"] = ("dark", None)
    else:
        state["capture"] = ("ok", None)
        view, _ = ability_viewport(pixels)
        state["tabs"] = tuple(
            any(detect(view, sidebar=sidebar) for sidebar in (True, False))
            for detect in (skill_tab_active, paragon_tab_active)
        )


def show_diagnostics(root, english, version, state, start_test, overlay_enabled):
    tr = lambda zh, en: en if english else zh
    existing = state.get("dialog")
    if existing is not None:
        existing.lift()
        existing.focus_set()
        return
    dialog = tk.Toplevel(root)
    dialog.title(tr("环境诊断", "Environment diagnostics"))
    pinned = tk.BooleanVar(master=dialog, value=True)
    dialog.attributes("-topmost", True)
    state.update(dialog=dialog, open=True)
    body = ttk.Frame(dialog, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=tr(
        "保持此窗口打开，切回游戏并复现问题，再回来查看最近一次结果。",
        "Keep this window open, switch to the game and reproduce the issue, then return to see the last result.",
    ), wraplength=460).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    body.columnconfigure(1, weight=1)
    labels = {}
    fields = (
        ("system", "系统与版本", "System and version"),
        ("foreground", "游戏位于前台", "Game in foreground"),
        ("game", "最近识别到的游戏", "Last detected game"),
        ("client", "游戏客户区", "Game client area"),
        ("dpi", "游戏窗口 DPI", "Game window DPI"),
        ("capture_mode", "采集模式", "Capture mode"),
        ("capture", "最近游戏截图", "Last game capture"),
        ("tabs", "技能树 / 巅峰盘标签", "Skill / Paragon tabs"),
        ("maps", "已载入地图区域", "Map regions loaded"),
        ("overlay", "浮层开关", "Overlay toggle"),
        ("render", "浮层绘制", "Overlay rendering"),
        ("worker", "识别线程", "Recognition worker"),
        ("test", "测试浮层", "Overlay test"),
    )
    for row, (key, zh, en) in enumerate(fields, 1):
        ttk.Label(body, text=tr(zh, en)).grid(row=row, column=0, sticky="nw", padx=(0, 16), pady=2)
        label = ttk.Label(body, wraplength=400)
        label.grid(row=row, column=1, sticky="w", pady=2)
        labels[key] = label

    unknown = tr("等待采样", "Waiting for sample")
    status_text = {
        "not_checked": unknown,
        "ok": tr("正常", "OK"),
        "dark": tr("画面接近全黑", "Frame is nearly black"),
        "failed": tr("失败", "Failed"),
        "armed": tr("请在 30 秒内切回游戏", "Switch to the game within 30 seconds"),
        "shown": tr("Windows 已接受测试浮层绘制", "Windows accepted the test overlay"),
        "timeout": tr("等待游戏超时", "Timed out waiting for the game"),
    }

    def status(value):
        name, error = value
        return f"{status_text[name]} (Win32 {error})" if error is not None else status_text[name]

    def refresh():
        if state.get("dialog") is not dialog:
            return
        in_game, lookup_error = state.get("foreground", (False, None))
        process, bounds, dpi = state.get("game", (None, None, 0))
        yes, no = tr("是", "Yes"), tr("否", "No")
        tabs = state.get("tabs")
        render = state.get("render", ("not_checked", None))

        def capture_mode_value():
            text = {
                "dxgi": tr("DXGI 视频流", "DXGI video stream"),
                "gdi": tr("GDI 截图", "GDI screenshot"),
            }.get(state.get("capture_mode"), unknown)
            latency = state.get("capture_latency_ms")
            if latency is not None and state.get("capture_mode") in ("dxgi", "gdi"):
                text = f"{text} · {tr('延迟', 'Latency')} {latency:.0f} ms"
            return text

        values = {
            "system": f"{platform.system()} {platform.version()} · {platform.machine()} · D4Tools {version}",
            "foreground": f"{no} (Win32 {lookup_error})" if lookup_error is not None else (yes if in_game else no),
            "game": process or unknown,
            "client": f"{bounds[0]} × {bounds[1]}" if bounds else unknown,
            "dpi": str(dpi) if dpi else unknown,
            "capture_mode": capture_mode_value(),
            "capture": status(state.get("capture", ("not_checked", None))),
            "tabs": " / ".join(yes if visible else no for visible in tabs) if tabs is not None else unknown,
            "maps": str(state.get("maps", 0)),
            "overlay": tr("开启", "On") if overlay_enabled() else tr("关闭", "Off"),
            "render": status(render),
            "worker": tr("已停止，请重启工具", "Stopped. Restart D4Tools.") if state.get("worker_error")
                      else tr("运行中", "Running"),
            "test": status(state.get("test", ("not_checked", None))),
        }
        for key, value in values.items():
            labels[key].configure(text=value)
        dialog.after(300, refresh)

    def export():
        filename = filedialog.asksaveasfilename(
            parent=dialog, title=tr("导出诊断报告", "Export diagnostic report"),
            initialfile="D4Tools-diagnostics.json", defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if not filename:
            return
        report = {
            "app_version": version,
            "windows_build": platform.version(),
            "architecture": platform.machine(),
            "foreground_game_and_lookup_error": state.get("foreground"),
            "last_game_executable_client_size_dpi": state.get("game"),
            "capture_mode": state.get("capture_mode"),
            "capture_latency_ms": state.get("capture_latency_ms"),
            "capture_status_and_win32_error": state.get("capture"),
            "skill_and_paragon_tabs_detected": state.get("tabs"),
            "loaded_map_regions": state.get("maps", 0),
            "overlay_enabled": overlay_enabled(),
            "render_status_and_win32_error": state.get("render"),
            "test_status_and_win32_error": state.get("test"),
            "last_errors": state.get("errors", {}).copy(),
        }
        try:
            Path(filename).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            messagebox.showerror(dialog.title(), str(exc), parent=dialog)
        else:
            messagebox.showinfo(dialog.title(), tr("诊断报告已保存。", "Diagnostic report saved."), parent=dialog)

    buttons = ttk.Frame(body)
    buttons.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="ew", pady=(12, 0))
    ttk.Button(buttons, text=tr("测试浮层", "Test overlay"), command=start_test).pack(side="left")
    ttk.Button(buttons, text=tr("导出诊断报告", "Export diagnostic report"), command=export).pack(side="left", padx=8)
    ttk.Checkbutton(
        buttons, text=tr("置顶", "Always on top"), variable=pinned,
        command=lambda: dialog.attributes("-topmost", pinned.get()),
    ).pack(side="right")

    def close():
        state.update(dialog=None, open=False)
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", close)
    refresh()
