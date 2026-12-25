# -*- coding: utf-8 -*-
"""USB-UART 波形小工具（绿色版 / 单文件）
USB-UART Waveform Tool (portable, single file)

作者 / Author：岭南隐士 Lingnan Hermit <lihua.long@out.com>

功能 / Features：
  1. 串口收发：文本 / HEX，行尾可选，支持循环发送
     Serial send & receive: text / HEX, selectable line ending, repeat send
  2. 波形显示：自动解析接收数据中的数值，最多 4 通道实时曲线
     Waveform: parse numbers from received data, up to 4 real-time channels
  3. 演示模式：没有硬件也能预览波形效果
     Demo mode: preview waveforms without hardware
  4. 绿色版：用 build_green_exe.bat 打包成免安装单文件 exe
     Portable: build a single-file exe with build_green_exe.bat

数据格式 / Data format：每行一组数值，逗号或空格分隔 / one line of values,
comma or space separated, e.g.
    "12.5,30.2,55.0"  or  "12.5 30.2 55.0"
每列对应一个通道（CH1/CH2/CH3/CH4）/ each column is one channel.

依赖 / Requires：pyserial
"""

import itertools
import json
import math
import os
import queue
import random
import re
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, messagebox, ttk

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # 未安装 pyserial 时仍可启动并提示
    serial = None
    list_ports = None


APP_TITLE = "USB-UART 波形工具 Waveform Tool  v1.1  ·  岭南隐士 Lingnan Hermit"
AUTHOR = "岭南隐士 Lingnan Hermit  ·  lihua.long@out.com"

HELP_TEXT = """USB-UART 波形工具 Waveform Tool  v1.1    使用说明 / Help

作者 Author：岭南隐士 Lingnan Hermit    lihua.long@out.com

一、连接设备 / 1. Connect
  1. 用 USB 转串口线把设备接到电脑。
     Connect the device with a USB-to-UART cable.
  2. 点“刷新”，在“串口”下拉框选择设备（也可直接输入 COM5）。
     Click “Refresh” and pick the port (or type COM5 directly).
  3. 选择波特率（默认 115200），点“打开串口”。
     Choose the baud rate (default 115200) and click “Open”.
  4. 连接成功后显示“● 已连接 COMx”；再次点击按钮即关闭串口。
     Status shows “● 已连接 / Connected”. Click again to close the port.

二、波形数据格式 / 2. Data format (important)
  每行一组数值，逗号或空格分隔，一列一个通道，最多 4 通道：
  One line of values per sample, comma or space separated, up to 4 channels:
      12.5,30.2,55.0
      12.5 30.2 55.0
  带标签也可以，标签里的数字会被忽略：
  Labels are allowed; numbers inside labels are ignored:
      温度=25.3 湿度=60.1
  每行生成一个波形点，行越密曲线越平滑。
  Each line adds one point; a higher rate gives a smoother curve.
  没有硬件时点“演示数据”预览 3 通道效果。
  Click “Demo” to preview 3 channels without hardware.

三、接收区 / 3. Receive
  · 时间戳 / Time：每条数据前加 [时:分:秒.毫秒] / add a timestamp.
  · HEX：以十六进制显示收到的字节 / show received bytes in hex.
  · 仅波形 / Wave only：不打印日志，适合高速数据 / no text log, best for high rates.
  · 清空 / Clear：清空当前日志 / clear the log.
  · 保存 / Save：把接收内容另存为 txt / save the log as a txt file.

四、发送数据 / 4. Send
  · 输入内容后点“发送”或按 Ctrl+Enter / type text, click Send or press Ctrl+Enter.
  · HEX：按十六进制发送，支持 “AA BB 01”、“0xAA,0xBB” / send hex bytes.
  · 行尾 / EOL：\\r\\n、\\n、\\r 或无 / or none; AT commands usually use \\r\\n.
  · 循环 / Repeat：按“间隔”毫秒重复发送，取消勾选停止
    resend every interval (ms); uncheck to stop.

五、波形区 / 5. Waveform
  · 点数 / Points：窗口保留的采样点数，越大历史越长 / points kept in view.
  · 自动缩放 / Auto Y：自动调整 Y 轴；取消后可手填最小 / 最大
    auto Y range; uncheck to set Y min / max manually.
  · 清空波形 / Clear：只清曲线，不影响日志和串口 / clears the curve only.

六、常见问题 / 6. FAQ
  · 打不开串口 / Cannot open port：确认驱动已安装、串口未被占用；
    “拒绝访问”通常是串口助手、Arduino IDE 正在占用该口。
    Check the driver and that no other app (serial monitor, Arduino IDE)
    is using the same port.
  · 没有波形 / No waveform：确认设备按行发送数字且行尾带 \\n 或 \\r；
    可看接收区原始数据核对格式。
    Make sure the device sends numbers line by line, ended with \\n or \\r.
  · 数据量大卡顿 / Lag at high rate：勾选“仅波形”并调小“点数”。
    Enable “Wave only” and reduce “Points”.
  · 配置保存 / Config：关闭时自动写入 exe 同目录的 usb_uart_config.json。
    Settings are saved next to the exe automatically.

绿色版 / Portable：只有一个 exe，双击即用，不写注册表；
删除 exe 和 usb_uart_config.json 即可卸载。
Single exe, no installation, no registry writes; delete the exe and
usb_uart_config.json to remove it.
"""
CONFIG_NAME = "usb_uart_config.json"
MAX_CHANNELS = 4
MAX_LOG_LINES = 4000


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def enable_dpi_awareness():
    """Windows 高分屏下避免界面模糊。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
    except ImportError:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def app_dir():
    """程序所在目录（打包成 exe 后取 exe 所在目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def config_path():
    return os.path.join(app_dir(), CONFIG_NAME)


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 数据解析：字节流 -> 每行若干数值
# --------------------------------------------------------------------------- #
NUM_RE = re.compile(rb"(?<![A-Za-z0-9_.])[-+]?(?:\d+\.\d+|\d+)(?:[eE][-+]?\d+)?")


class StreamParser:
    """按 \\n / \\r 切行，并把每行中的数字解析为浮点数列表。"""

    MAX_BUFFER = 1 << 16

    def __init__(self):
        self._buf = bytearray()

    def reset(self):
        self._buf.clear()

    def feed(self, data):
        """输入 bytes，返回 [(原始行 bytes, [数值...]), ...]。"""
        self._buf.extend(data)
        if len(self._buf) > self.MAX_BUFFER:
            del self._buf[: len(self._buf) - self.MAX_BUFFER]

        frames = []
        while True:
            i_n = self._buf.find(b"\n")
            i_r = self._buf.find(b"\r")
            hits = [i for i in (i_n, i_r) if i >= 0]
            if not hits:
                break
            idx = min(hits)
            raw = bytes(self._buf[:idx]).strip(b" \t")
            del self._buf[: idx + 1]
            if not raw:
                continue
            frames.append((raw, self._parse(raw)))
        return frames

    @staticmethod
    def _parse(raw):
        vals = []
        for m in NUM_RE.finditer(raw):
            try:
                vals.append(float(m.group()))
            except ValueError:
                continue
            if len(vals) >= MAX_CHANNELS:
                break
        return vals


class SerialReader(threading.Thread):
    """后台读取串口，把数据放进队列交给界面线程。"""

    def __init__(self, ser, out_queue):
        super().__init__(daemon=True)
        self.ser = ser
        self.out_queue = out_queue
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                waiting = self.ser.in_waiting
                data = self.ser.read(waiting if waiting > 0 else 1)
                if data:
                    self.out_queue.put(("rx", data))
            except Exception as exc:  # 串口被拔出等情况
                if not self._stop_event.is_set():
                    self.out_queue.put(("err", str(exc)))
                break


# --------------------------------------------------------------------------- #
# 波形画布
# --------------------------------------------------------------------------- #
class WavePlot(tk.Canvas):
    def __init__(self, master, colors, **kwargs):
        super().__init__(
            master,
            bg="#0b1220",
            highlightthickness=0,
            **kwargs,
        )
        self.colors = colors
        self.window = 500
        self.autoscale = True
        self.ymin = -1.0
        self.ymax = 1.0
        self._datas = []
        self._dirty = True

    def set_options(self, window, autoscale, ymin, ymax):
        self.window = window
        self.autoscale = autoscale
        self.ymin = ymin
        self.ymax = ymax
        self._dirty = True

    def update_data(self, datas):
        self._datas = datas
        self._dirty = True

    @staticmethod
    def _fmt(value):
        return f"{value:.4g}"

    def redraw(self):
        if not self._dirty:
            return
        self._dirty = False

        width = self.winfo_width()
        height = self.winfo_height()
        self.delete("all")
        if width < 80 or height < 80:
            return

        ml, mr, mt, mb = 62, 18, 30, 34
        x0, x1 = ml, width - mr
        y0, y1 = mt, height - mb

        # 网格
        for i in range(5):
            y = y0 + (y1 - y0) * i / 4
            self.create_line(x0, y, x1, y, fill="#1e293b")
        for i in range(7):
            x = x0 + (x1 - x0) * i / 6
            self.create_line(x, y0, x, y1, fill="#1e293b")
        self.create_rectangle(x0, y0, x1, y1, outline="#334155")

        datas = [d for d in self._datas if d]
        n = max((len(d) for d in datas), default=0)
        if n == 0:
            self.create_text(
                (x0 + x1) / 2,
                (y0 + y1) / 2,
                text="等待数据… Waiting for data\n每行一组数值 / one line of values, e.g.  12.5,30.2,55.0",
                fill="#64748b",
                font=("Microsoft YaHei UI", 10),
                justify="center",
            )
            return

        # Y 轴范围
        if self.autoscale:
            lo = min(min(d) for d in datas)
            hi = max(max(d) for d in datas)
            if hi - lo < 1e-9:
                lo -= 1.0
                hi += 1.0
            pad = (hi - lo) * 0.12
            lo -= pad
            hi += pad
        else:
            lo, hi = self.ymin, self.ymax
            if hi - lo < 1e-9:
                hi = lo + 1.0

        # Y 轴刻度
        for i in range(5):
            y = y0 + (y1 - y0) * i / 4
            val = hi - (hi - lo) * i / 4
            self.create_text(
                x0 - 8, y,
                text=self._fmt(val),
                anchor="e", fill="#94a3b8",
                font=("Consolas", 9),
            )

        # 曲线（按像素抽稀，避免高点数卡顿）
        dx = (x1 - x0) / max(1, n - 1)
        stride = max(1, int(n / max(1, (x1 - x0) * 2)))
        for idx, data in enumerate(datas):
            if len(data) < 2:
                continue
            color = self.colors[idx % len(self.colors)]
            offset = n - len(data)
            points = []
            for i in range(0, len(data), stride):
                value = data[i]
                px = x0 + dx * (offset + i)
                py = y0 + (hi - value) / (hi - lo) * (y1 - y0)
                points.extend((px, py))
            if len(points) >= 4:
                self.create_line(*points, fill=color, width=1.6)

        # X 轴说明 + 图例
        self.create_text(
            x1, y1 + 14,
            text=f"窗口 / window {n} 点",
            anchor="e", fill="#64748b", font=("Consolas", 9),
        )
        for idx, data in enumerate(datas):
            if not data:
                continue
            color = self.colors[idx % len(self.colors)]
            lx = x0 + 12
            ly = y0 + 14 + idx * 18
            self.create_rectangle(lx, ly - 5, lx + 10, ly + 5, fill=color, outline="")
            self.create_text(
                lx + 16, ly,
                text=f"CH{idx + 1}  {self._fmt(data[-1])}",
                anchor="w", fill="#e2e8f0", font=("Consolas", 9),
            )


# --------------------------------------------------------------------------- #
# 主界面
# --------------------------------------------------------------------------- #
class App(tk.Tk):
    COLORS = ["#22d3ee", "#f59e0b", "#a3e635", "#f472b6"]
    BAUD_LIST = ["9600", "19200", "38400", "57600", "115200",
                 "230400", "460800", "921600", "1000000", "2000000"]
    EOLS = {"\\r\\n": b"\r\n", "\\n": b"\n", "\\r": b"\r", "无": b""}
    WINDOWS = ["200", "500", "1000", "2000", "5000", "10000"]

    def __init__(self):
        super().__init__()
        self.cfg = load_config()

        self.title(APP_TITLE)
        self.geometry("1200x760")
        self.minsize(940, 600)
        self._base_font = ("Microsoft YaHei UI", 9)

        # ---- 运行状态 ----
        self.ser = None
        self.reader = None
        self.rx_q = queue.Queue()
        self.parser = StreamParser()
        self.ch_data = [deque(maxlen=60000) for _ in range(MAX_CHANNELS)]
        self.ch_last = [0.0] * MAX_CHANNELS
        self.ch_seen = 0
        self.rx_bytes = 0
        self.tx_bytes = 0
        self.points_total = 0
        self._points_win = 0
        self._last_stat = time.time()
        self.window_size = 500
        self._demo_stop = None
        self._last_loop_send = 0.0
        self._ports = {}

        # ---- 变量 ----
        self.port_var = tk.StringVar(value=self.cfg.get("port", ""))
        self.baud_var = tk.StringVar(value=str(self.cfg.get("baud", "115200")))
        self.status_var = tk.StringVar(value="● 未连接 / Disconnected")
        self.ts_var = tk.BooleanVar(value=bool(self.cfg.get("timestamp", True)))
        self.hex_rx_var = tk.BooleanVar(value=bool(self.cfg.get("hex_rx", False)))
        self.silence_var = tk.BooleanVar(value=bool(self.cfg.get("silence", False)))
        self.hex_tx_var = tk.BooleanVar(value=bool(self.cfg.get("hex_tx", False)))
        self.eol_var = tk.StringVar(value=self.cfg.get("eol", "\\r\\n"))
        self.loop_var = tk.BooleanVar(value=False)
        self.loop_ms_var = tk.StringVar(value=str(self.cfg.get("loop_ms", "1000")))
        self.window_var = tk.StringVar(value=str(self.cfg.get("window", "500")))
        self.autoscale_var = tk.BooleanVar(value=bool(self.cfg.get("autoscale", True)))
        self.ymin_var = tk.StringVar(value=str(self.cfg.get("ymin", "-1")))
        self.ymax_var = tk.StringVar(value=str(self.cfg.get("ymax", "1")))
        self.stats_var = tk.StringVar(value="就绪 / Ready")

        self._build_style()
        self._build_status()
        self._build_toolbar()
        self._build_body()
        self._apply_plot_options()
        self.refresh_ports()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<F1>", lambda e: self.show_help())
        self.after(25, self._poll_rx)
        self.after(40, self._render)
        self.after(100, self._loop_tick)

    # ------------------------------------------------------------------ UI --
    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.option_add("*Font", self._base_font)
        style.configure("TButton", padding=(8, 3))
        style.configure("TLabelframe.Label", foreground="#334155")
        style.configure("TCheckbutton", background=self.cget("bg"))

    def _build_status(self):
        bar = tk.Frame(self, bg="#e2e8f0")
        bar.pack(side="bottom", fill="x")
        tk.Label(
            bar, textvariable=self.stats_var, anchor="w",
            bg="#e2e8f0", fg="#334155", padx=10, pady=3,
            font=("Consolas", 9),
        ).pack(side="left")
        tk.Label(
            bar, text=AUTHOR, anchor="e",
            bg="#e2e8f0", fg="#64748b", padx=10, pady=3,
            font=self._base_font,
        ).pack(side="right")

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(10, 8, 10, 4))
        bar.pack(side="top", fill="x")

        ttk.Label(bar, text="串口 / Port").pack(side="left")
        self.port_cb = ttk.Combobox(bar, textvariable=self.port_var, width=26)
        self.port_cb.pack(side="left", padx=(6, 4))
        ttk.Button(bar, text="刷新 / Refresh", width=12, command=self.refresh_ports).pack(side="left")

        ttk.Label(bar, text="波特率 / Baud").pack(side="left", padx=(12, 0))
        ttk.Combobox(
            bar, textvariable=self.baud_var, values=self.BAUD_LIST, width=9,
        ).pack(side="left", padx=6)

        self.open_btn = ttk.Button(bar, text="打开串口 / Open", width=14, command=self.toggle_serial)
        self.open_btn.pack(side="left", padx=(6, 0))
        self.demo_btn = ttk.Button(bar, text="演示数据 / Demo", width=14, command=self.toggle_demo)
        self.demo_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="帮助 / Help F1", width=13, command=self.show_help).pack(side="left")

        self.status_lbl = tk.Label(
            bar, textvariable=self.status_var, fg="#b91c1c",
            bg=self.cget("bg"), font=self._base_font,
        )
        self.status_lbl.pack(side="left", padx=(10, 0))

    def _build_body(self):
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 6))

        # ---------------- 左侧：接收 + 发送 ----------------
        left = ttk.Frame(pw)
        pw.add(left, weight=0)

        rx_box = ttk.LabelFrame(left, text=" 接收数据 / Receive ", padding=6)
        rx_box.pack(fill="both", expand=True)

        opt = ttk.Frame(rx_box)
        opt.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(opt, text="时间戳 / Time", variable=self.ts_var).pack(side="left")
        ttk.Checkbutton(opt, text="HEX", variable=self.hex_rx_var).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(opt, text="仅波形 / Wave only", variable=self.silence_var).pack(side="left", padx=(8, 0))
        ttk.Button(opt, text="清空 / Clear", width=11, command=self.clear_log).pack(side="right")
        ttk.Button(opt, text="保存 / Save", width=11, command=self.save_log).pack(side="right", padx=(0, 4))

        rx_wrap = ttk.Frame(rx_box)
        rx_wrap.pack(fill="both", expand=True)
        self.rx_text = tk.Text(
            rx_wrap, width=48, height=18, wrap="none",
            font=("Consolas", 9), bg="#0b1220", fg="#e2e8f0",
            insertbackground="#e2e8f0", relief="flat", padx=8, pady=6,
            state="disabled",
        )
        rx_sb = ttk.Scrollbar(rx_wrap, orient="vertical", command=self.rx_text.yview)
        self.rx_text.configure(yscrollcommand=rx_sb.set)
        self.rx_text.pack(side="left", fill="both", expand=True)
        rx_sb.pack(side="right", fill="y")

        send_box = ttk.LabelFrame(left, text=" 发送数据 / Send ", padding=6)
        send_box.pack(fill="x", pady=(6, 0))

        self.send_text = tk.Text(
            send_box, width=48, height=3, wrap="word",
            font=("Consolas", 9), bg="#f8fafc", fg="#0f172a",
            relief="solid", borderwidth=1, padx=6, pady=4,
        )
        self.send_text.pack(fill="x")
        self.send_text.bind("<Control-Return>", lambda e: (self._send(True), "break")[1])

        opts = ttk.Frame(send_box)
        opts.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(opts, text="HEX", variable=self.hex_tx_var).pack(side="left")
        ttk.Label(opts, text="行尾 / EOL").pack(side="left", padx=(10, 4))
        ttk.Combobox(
            opts, textvariable=self.eol_var, values=list(self.EOLS),
            width=6, state="readonly",
        ).pack(side="left")
        ttk.Checkbutton(opts, text="循环 / Repeat", variable=self.loop_var).pack(side="left", padx=(12, 0))
        ttk.Label(opts, text="间隔 / Interval").pack(side="left", padx=(8, 4))
        ttk.Entry(opts, textvariable=self.loop_ms_var, width=6).pack(side="left")
        ttk.Label(opts, text="ms").pack(side="left", padx=(2, 0))
        ttk.Button(opts, text="发送 / Send", width=11, command=lambda: self._send(True)).pack(side="right")

        # ---------------- 右侧：波形 ----------------
        right = ttk.Frame(pw)
        pw.add(right, weight=1)

        bar2 = ttk.Frame(right)
        bar2.pack(fill="x", pady=(4, 4))
        ttk.Label(bar2, text="点数 / Points").pack(side="left")
        win_cb = ttk.Combobox(
            bar2, textvariable=self.window_var, values=self.WINDOWS, width=8,
        )
        win_cb.pack(side="left", padx=(6, 0))
        win_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_plot_options())
        ttk.Checkbutton(
            bar2, text="自动缩放 / Auto Y", variable=self.autoscale_var,
            command=self._apply_plot_options,
        ).pack(side="left", padx=(14, 0))
        ttk.Label(bar2, text="Y 最小 / min").pack(side="left", padx=(12, 4))
        self.ymin_entry = ttk.Entry(bar2, textvariable=self.ymin_var, width=7)
        self.ymin_entry.pack(side="left")
        ttk.Label(bar2, text="Y 最大 / max").pack(side="left", padx=(8, 4))
        self.ymax_entry = ttk.Entry(bar2, textvariable=self.ymax_var, width=7)
        self.ymax_entry.pack(side="left")
        for entry in (self.ymin_entry, self.ymax_entry):
            entry.bind("<Return>", lambda e: self._apply_plot_options())
            entry.bind("<FocusOut>", lambda e: self._apply_plot_options())
        ttk.Button(bar2, text="清空波形 / Clear", width=14, command=self.clear_wave).pack(side="right")

        self.plot = WavePlot(right, self.COLORS)
        self.plot.pack(fill="both", expand=True)

    # -------------------------------------------------------------- 串口 --
    def refresh_ports(self):
        labels = []
        self._ports = {}
        if list_ports is not None:
            try:
                for p in list_ports.comports():
                    label = f"{p.device}  {p.description}"
                    labels.append(label)
                    self._ports[label] = p.device
            except Exception:
                pass
        self.port_cb["values"] = labels
        if labels and self.port_var.get() not in labels:
            self.port_var.set(labels[0])

    def toggle_serial(self):
        if self.ser is not None:
            self._close_serial()
            return

        if serial is None:
            messagebox.showerror(
                "缺少依赖 / Missing dependency",
                "未安装 pyserial，请先执行：\npip install pyserial\n\n"
                "pyserial is required. Please run:\npip install pyserial",
            )
            return

        label = self.port_var.get().strip()
        device = self._ports.get(label)
        if not device:
            device = label.split()[0] if label else ""
        if not device:
            messagebox.showwarning(
                "提示 / Notice",
                "请选择或输入串口，例如 COM5\nSelect or type a port, e.g. COM5",
            )
            return

        try:
            baud = int(self.baud_var.get())
        except ValueError:
            messagebox.showwarning(
                "提示 / Notice",
                "波特率必须是整数\nBaud rate must be an integer",
            )
            return

        try:
            ser = serial.Serial(device, baud, timeout=0.1)
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
        except Exception as exc:
            messagebox.showerror("打开串口失败 / Cannot open port", f"{device}: {exc}")
            return

        if self._demo_stop is not None:
            self.toggle_demo()

        self.ser = ser
        self.reader = SerialReader(ser, self.rx_q)
        self.reader.start()
        self.open_btn.configure(text="关闭串口 / Close")
        self.status_var.set(f"● 已连接 / Connected {device} @ {baud}")
        self.status_lbl.configure(fg="#15803d")

    def _close_serial(self):
        if self.reader is not None:
            self.reader.stop()
            self.reader = None
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        self.open_btn.configure(text="打开串口 / Open")
        self.status_var.set("● 未连接 / Disconnected")
        self.status_lbl.configure(fg="#b91c1c")

    # ------------------------------------------------------------ 接收处理 --
    def _poll_rx(self):
        try:
            while True:
                kind, payload = self.rx_q.get_nowait()
                if kind == "rx":
                    self._handle_rx(payload)
                elif kind == "err":
                    self._append_body(f"[串口错误 / UART error] {payload}\n")
                    self._close_serial()
                    break
        except queue.Empty:
            pass
        self.after(25, self._poll_rx)

    def _handle_rx(self, data):
        self.rx_bytes += len(data)
        if not self.silence_var.get():
            self._append_rx_text(data)
        for _raw, vals in self.parser.feed(data):
            if vals:
                self._push_values(vals)

    def _push_values(self, vals):
        count = min(len(vals), MAX_CHANNELS)
        if count > self.ch_seen:
            self.ch_seen = count
        for i in range(count):
            self.ch_last[i] = vals[i]
            self.ch_data[i].append(vals[i])
        self.points_total += 1
        self._points_win += 1

    @staticmethod
    def _timestamp():
        now = time.time()
        ms = int((now % 1) * 1000)
        return time.strftime("[%H:%M:%S", time.localtime(now)) + f".{ms:03d}] "

    def _append_rx_text(self, data):
        if self.hex_rx_var.get():
            chunks = [data[i:i + 16] for i in range(0, len(data), 16)]
            body = "\n".join(" ".join(f"{b:02X}" for b in c) for c in chunks) + "\n"
        else:
            body = data.decode("utf-8", "replace")
        if self.ts_var.get():
            body = self._timestamp() + body
        self._append_body(body)

    def _append_body(self, body):
        text = self.rx_text
        at_bottom = text.yview()[1] > 0.999
        text.configure(state="normal")
        text.insert("end", body)
        line_count = int(text.index("end-1c").split(".")[0])
        if line_count > MAX_LOG_LINES:
            text.delete("1.0", f"{line_count - MAX_LOG_LINES + 1000}.0")
        if at_bottom:
            text.see("end")
        text.configure(state="disabled")

    def clear_log(self):
        self.rx_text.configure(state="normal")
        self.rx_text.delete("1.0", "end")
        self.rx_text.configure(state="disabled")

    def save_log(self):
        content = self.rx_text.get("1.0", "end-1c")
        if not content:
            messagebox.showinfo("提示 / Notice", "没有可保存的内容\nNothing to save")
            return
        path = filedialog.asksaveasfilename(
            title="保存接收日志 / Save receive log",
            defaultextension=".txt",
            initialfile=time.strftime("uart_log_%Y%m%d_%H%M%S.txt"),
            filetypes=[("文本文件 / Text", "*.txt"), ("所有文件 / All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as exc:
            messagebox.showerror("保存失败 / Save failed", str(exc))
            return
        messagebox.showinfo("完成 / Done", f"已保存到 / Saved to:\n{path}")

    # ------------------------------------------------------------ 发送处理 --
    def _encode_payload(self, text):
        if self.hex_tx_var.get():
            cleaned = text.replace("0x", "").replace("0X", "")
            cleaned = re.sub(r"[^0-9A-Fa-f]", "", cleaned)
            if not cleaned:
                raise ValueError("HEX 内容为空 / Empty HEX input")
            if len(cleaned) % 2:
                raise ValueError("HEX 数据必须是偶数个十六进制字符 / HEX needs an even number of digits")
            return bytes.fromhex(cleaned)
        eol = self.EOLS.get(self.eol_var.get(), b"\r\n")
        return text.encode("utf-8") + eol

    def _send(self, alert=False):
        if self.ser is None:
            if alert:
                messagebox.showwarning("提示 / Notice", "串口未打开 / Port is not open")
            return False

        text = self.send_text.get("1.0", "end-1c")
        if not text.strip():
            if alert:
                messagebox.showwarning("提示 / Notice", "发送内容为空 / Nothing to send")
            return False

        try:
            payload = self._encode_payload(text)
        except ValueError as exc:
            if alert:
                messagebox.showerror("发送失败 / Send failed", str(exc))
            return False

        try:
            self.ser.write(payload)
            self.tx_bytes += len(payload)
        except Exception as exc:
            if alert:
                messagebox.showerror("发送失败 / Send failed", str(exc))
            self._close_serial()
            return False
        return True

    def _loop_tick(self):
        if self.loop_var.get() and self.ser is not None:
            try:
                interval = max(50, int(self.loop_ms_var.get()))
            except ValueError:
                interval = 1000
            now = time.time()
            if (now - self._last_loop_send) * 1000 >= interval:
                self._last_loop_send = now
                self._send(alert=False)
        self.after(50, self._loop_tick)

    # ------------------------------------------------------------ 波形显示 --
    def _apply_plot_options(self):
        try:
            window = max(50, int(self.window_var.get()))
        except ValueError:
            window = 500
            self.window_var.set("500")
        try:
            ymin = float(self.ymin_var.get())
        except ValueError:
            ymin = -1.0
            self.ymin_var.set("-1")
        try:
            ymax = float(self.ymax_var.get())
        except ValueError:
            ymax = 1.0
            self.ymax_var.set("1")
        if ymax <= ymin:
            ymax = ymin + 1.0

        auto = self.autoscale_var.get()
        state = "disabled" if auto else "normal"
        self.ymin_entry.configure(state=state)
        self.ymax_entry.configure(state=state)

        self.window_size = window
        self.plot.set_options(window, auto, ymin, ymax)
        self.plot.redraw()

    def _visible_lists(self):
        win = self.window_size
        result = []
        for i in range(self.ch_seen):
            data = self.ch_data[i]
            n = len(data)
            if n > win:
                result.append(list(itertools.islice(data, n - win, n)))
            else:
                result.append(list(data))
        return result

    def clear_wave(self):
        for d in self.ch_data:
            d.clear()
        self.ch_last = [0.0] * MAX_CHANNELS
        self.ch_seen = 0
        self.points_total = 0
        self._points_win = 0
        self.plot.update_data([])
        self.plot.redraw()

    def _render(self):
        self.plot.update_data(self._visible_lists())
        self.plot.redraw()

        now = time.time()
        elapsed = now - self._last_stat
        if elapsed >= 1.0:
            rate = int(self._points_win / elapsed)
            self._points_win = 0
            self._last_stat = now
            self.stats_var.set(
                f"RX {self.rx_bytes} B   |   TX {self.tx_bytes} B   |   "
                f"通道 / CH {self.ch_seen}   |   波形 / {rate} pts/s"
            )
        self.after(40, self._render)

    # -------------------------------------------------------------- 演示 --
    def toggle_demo(self):
        if self._demo_stop is not None:
            self._demo_stop.set()
            self._demo_stop = None
            self.demo_btn.configure(text="演示数据 / Demo")
            return

        if self.ser is not None:
            messagebox.showinfo(
                "提示 / Notice",
                "请先关闭串口，再启动演示数据\n"
                "Close the port before starting demo data",
            )
            return

        stop_event = threading.Event()
        self._demo_stop = stop_event
        self.demo_btn.configure(text="停止演示 / Stop")
        threading.Thread(target=self._demo_loop, args=(stop_event,), daemon=True).start()

    def _demo_loop(self, stop_event):
        start = time.time()
        while not stop_event.is_set():
            t = time.time() - start
            ch1 = 50 + 40 * math.sin(2 * math.pi * 0.5 * t)
            ch2 = 50 + 25 * math.sin(2 * math.pi * 0.9 * t + 1.2)
            ch3 = 50 + 15 * math.cos(2 * math.pi * 0.3 * t) + random.uniform(-2, 2)
            line = f"{ch1:.2f},{ch2:.2f},{ch3:.2f}\r\n".encode()
            self.rx_q.put(("rx", line))
            time.sleep(0.03)

    # -------------------------------------------------------------- 帮助 --
    def show_help(self):
        win = tk.Toplevel(self)
        win.title("使用说明 / Help - USB-UART 波形工具 Waveform Tool")
        win.geometry("780x660")
        win.minsize(560, 420)
        win.transient(self)
        win.bind("<Escape>", lambda e: win.destroy())

        body = ttk.Frame(win, padding=10)
        body.pack(fill="both", expand=True)
        text = tk.Text(
            body, wrap="word", font=("Microsoft YaHei UI", 10),
            bg="#f8fafc", fg="#0f172a", relief="flat",
            padx=16, pady=12, spacing1=2, spacing3=4,
        )
        sb = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.insert("1.0", HELP_TEXT)
        text.configure(state="disabled")
        text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        bottom = ttk.Frame(win, padding=(10, 0, 10, 10))
        bottom.pack(fill="x")
        tk.Label(
            bottom, text=AUTHOR, fg="#64748b",
            bg=self.cget("bg"), font=self._base_font,
        ).pack(side="left")
        ttk.Button(bottom, text="关闭 / Close", width=11, command=win.destroy).pack(side="right")

        text.focus_set()
        return win

    # -------------------------------------------------------------- 关闭 --
    def _on_close(self):
        if self._demo_stop is not None:
            self._demo_stop.set()
            self._demo_stop = None
        self._close_serial()
        save_config({
            "port": self.port_var.get(),
            "baud": self.baud_var.get(),
            "timestamp": self.ts_var.get(),
            "hex_rx": self.hex_rx_var.get(),
            "silence": self.silence_var.get(),
            "hex_tx": self.hex_tx_var.get(),
            "eol": self.eol_var.get(),
            "loop_ms": self.loop_ms_var.get(),
            "window": self.window_var.get(),
            "autoscale": self.autoscale_var.get(),
            "ymin": self.ymin_var.get(),
            "ymax": self.ymax_var.get(),
        })
        self.destroy()


def main():
    enable_dpi_awareness()
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
