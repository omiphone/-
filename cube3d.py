#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3x3 魔方 · 3D 鼠标版（tkinter + Pillow 抗锯齿渲染）

用法：python cube3d.py（打包后可直接双击 Cube3D.exe）

操作：
    鼠标：按住魔方块拖动转层；拖动空白处或右键拖动旋转视角（360° 任意方向）；
          右下角小窗固定显示背面，不能拖动
    按钮：打乱（随机 20 步）、重置、自定义打乱（点贴纸选颜色，可自动修正/取消）、
          存点（内存快照，不写文件）、回到存点
若当前解释器没有 tkinter 或 Pillow，会自动换用本机其它可用的 Python 启动。
需要图形桌面（Windows / macOS / Linux 桌面）：无显示器的服务器、GitHub Codespaces 等
只能运行  python3 cube3d.py --check  做逻辑自检，打不开窗口。
"""

from __future__ import annotations

import math
import os
import random
import sys
import time
from typing import Dict, List, Optional, Sequence, Tuple

# ---- 过滤 libpng 的无害警告 ----


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def _install_stderr_filter() -> None:
    """滤掉 libpng 直接写到 stderr 的无害警告 "libpng warning: iCCP: ..."。

    这是 Pillow/Tk 里的 libpng 解码内嵌旧 ICC 配置的 PNG 时打印的，Python 的
    warnings 机制拦不住，也不影响画面。做法：把 fd 2 接到管道上逐行过滤，其余
    输出原样转发回原来的 stderr；任何一步失败就静默放弃。
    """
    if getattr(_install_stderr_filter, '_installed', False):
        return
    try:
        import threading
        saved = os.dup(2)
        r, w = os.pipe()
        os.dup2(w, 2)
        os.close(w)
    except (OSError, AttributeError, ValueError):
        return
    _install_stderr_filter._installed = True  # type: ignore[attr-defined]
    tag = b'libpng warning'

    def keep(data: bytes) -> bool:
        """是否放行：完整行含标签才拦；不完整的尾巴只在可能是标签前缀时才先扣着。"""
        return not (tag in data or tag.startswith(data))

    def pump() -> None:
        buf = b''
        try:
            while True:
                chunk = os.read(r, 8192)
                if not chunk:
                    break
                buf += chunk
                while (nl := buf.find(b'\n')) >= 0:
                    line, buf = buf[:nl + 1], buf[nl + 1:]
                    if keep(line):
                        _write_all(saved, line)
                if buf and keep(buf):        # 不完整的行：不可能是警告就先转发，免得退出时丢掉
                    _write_all(saved, buf)
                    buf = b''
            if buf and keep(buf):
                _write_all(saved, buf)
        except OSError:
            pass

    t = threading.Thread(target=pump, name='libpng-stderr-filter', daemon=True)
    t.start()

    def _drain() -> None:
        """退出前把管道里剩余的行转发完，免得最后一条报错/提示被丢掉。"""
        try:
            sys.stderr.flush()
            os.close(2)          # 关闭写端（fd 2 是 dup2(w,2) 后的唯一引用），pump 读到 EOF
        except (OSError, ValueError):
            pass
        t.join(1.0)
        try:
            os.dup2(saved, 2)    # 还原 stderr，解释器收尾时的输出直通
        except OSError:
            pass

    import atexit
    atexit.register(_drain)


_install_stderr_filter()

# ---- 依赖引导：默认解释器可能没有 tkinter / Pillow，自动找一个能用的 ----

_PROBE = 'import tkinter; from PIL import Image, ImageDraw, ImageTk'

try:
    import tkinter as tk
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # pragma: no cover
    if getattr(sys, 'frozen', False):   # 打包成 exe 后没法换解释器，直接报错
        raise

    def _find_python() -> Optional[List[str]]:
        import subprocess
        if os.name == 'nt':
            candidates = [[r'F:\python3\python.exe'], [r'F:\anaconda3\python.exe'], ['py', '-3']]
        else:
            candidates = [['python3'], ['/usr/bin/python3'], ['/usr/local/bin/python3'], ['python']]
        me = os.path.abspath(sys.executable).lower()
        for cmd in candidates:
            try:
                probe = subprocess.run(cmd + ['-c', _PROBE],
                                       capture_output=True, timeout=20)
            except Exception:
                continue
            if probe.returncode == 0 and os.path.abspath(cmd[0]).lower() != me:
                return cmd
        return None

    _py = _find_python()
    if _py is None:
        sys.stderr.write(
            '当前 Python 缺少 tkinter 或 Pillow，且没有找到其它可用的解释器。\n'
            '  Pillow：pip install pillow\n'
            '  tkinter（Windows）：重装官方 Python 时勾选 tcl/tk；\n'
            '  tkinter（Debian/Ubuntu）：sudo apt install python3-tk（注意要给同一个解释器装）。\n'
        )
        raise SystemExit(1)
    import subprocess
    raise SystemExit(subprocess.call(_py + [os.path.abspath(__file__), *sys.argv[1:]]))

Vector = Tuple[int, int, int]
Point = Tuple[float, float, float]

# 六个面的法向、颜色字母，以及贴纸平面内的两个切向 (right, up)
FACE_NORMALS: Dict[str, Vector] = {
    'U': (0, 1, 0), 'D': (0, -1, 0), 'F': (0, 0, 1),
    'B': (0, 0, -1), 'R': (1, 0, 0), 'L': (-1, 0, 0),
}
NORMAL_TO_FACE: Dict[Vector, str] = {n: f for f, n in FACE_NORMALS.items()}
TANGENTS: Dict[Vector, Tuple[Vector, Vector]] = {
    (0, 1, 0): ((1, 0, 0), (0, 0, -1)), (0, -1, 0): ((1, 0, 0), (0, 0, 1)),
    (0, 0, 1): ((1, 0, 0), (0, 1, 0)), (0, 0, -1): ((-1, 0, 0), (0, 1, 0)),
    (1, 0, 0): ((0, 0, -1), (0, 1, 0)), (-1, 0, 0): ((0, 0, 1), (0, 1, 0)),
}
COLOR_CHARS = {'U': '白', 'D': '黄', 'F': '绿', 'B': '蓝', 'R': '红', 'L': '橙'}

# 黄偏亮柠檬黄、橙偏深橘红，避免两者混淆
DEFAULT_PALETTE: Dict[str, str] = {
    'U': '#f5f5f5', 'D': '#ffe000', 'F': '#00a651',
    'B': '#0051ba', 'R': '#c41e3a', 'L': '#e8590c',
}

# 几何
CAM_D = 8.6               # 相机到魔方中心的距离（决定透视强度）
TWO_THIRDS = 2.0 / 3.0
STICKER_HALF = 0.30       # 贴纸半边长
STICKER_RADIUS = 0.09     # 贴纸圆角半径
CORNER_SEGMENTS = 5       # 每个圆角的分段数
CELL_HALF = 1.0 / 3.0     # 方块拾取范围半边长：铺满整格，块间缝隙也算在方块内
DRAG_THRESHOLD_SQ = 64    # 拖动判定阈值（像素²）

# 配色：浅色渐变背景 + 深色魔方本体，对比明显
BODY = '#14181f'; BG_TOP = '#f4f7fb'; BG_BOTTOM = '#c2d0e4'; BG = '#dbe3ee'
BTN_BG = '#2a3142'; BTN_ACTIVE = '#3b465e'; BTN_FG = '#eef2f8'
TEXT = '#1b2430'; HINT_FG = '#5a6b82'; ROW_BG = '#f6f9fd'
SELECT_COLOR = '#1e6fff'; SOLVED_FG = '#15803d'; UNSOLVED_FG = '#b45309'
NOTIFY_FG = '#1d4ed8'; ERROR_FG = '#c62828'

SS_FAST = 3               # 动画中的超采样倍数
SS_IDLE = 5               # 静止时的超采样倍数
TURN_TIME = 0.18          # 单次转层动画时长（秒）
FRAME_MS = 8              # 动画帧间隔（毫秒）
ORBIT_DAMPING = 0.30      # 视角每帧向目标靠拢的比例（越小越"软"）
FLING_KEEP = 0.82         # 松手惯性每帧衰减系数
FLING_GAIN = 0.50         # 松手惯性初速度比例
BACK_PANEL = 176          # 右下角"背面"小窗边长（像素）
BACK_ZOOM = 1.85          # 小窗缩放系数

# ---- 数学小工具 ----


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vector, b: Vector) -> Vector:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _neg(v: Vector) -> Vector:
    return (-v[0], -v[1], -v[2])


def _normalize(v: Sequence[float]) -> Tuple[float, float, float]:
    length = math.sqrt(sum(c * c for c in v)) or 1.0
    return (v[0] / length, v[1] / length, v[2] / length)


LIGHT = _normalize((0.30, 0.55, 0.78))


def _rotate_vec(v: Vector, axis: int, sign: int) -> Vector:
    """绕坐标轴旋转 90°：axis 0/1/2 = x/y/z，sign +1/-1 为右手正/反向。"""
    x, y, z = v
    if axis == 0:
        return (x, -z, y) if sign > 0 else (x, z, -y)
    if axis == 1:
        return (z, y, -x) if sign > 0 else (-z, y, x)
    return (-y, x, z) if sign > 0 else (y, -x, z)


def _rotate_about(p: Point, axis: int, angle: float) -> Point:
    """绕坐标轴旋转任意角度（弧度），用于转动动画的插值。"""
    x, y, z = p
    c, s = math.cos(angle), math.sin(angle)
    if axis == 0:
        return (x, y * c - z * s, y * s + z * c)
    if axis == 1:
        return (x * c + z * s, y, -x * s + z * c)
    return (x * c - y * s, x * s + y * c, z)


# ---- 视角旋转：四元数（任意方向自由旋转，无上下限、无万向锁） ----

Quat = Tuple[float, float, float, float]
AXIS_X = (1.0, 0.0, 0.0)
AXIS_Y = (0.0, 1.0, 0.0)


def _q_from_axis(axis: Sequence[float], angle: float) -> Quat:
    """绕单位轴 axis 转 angle 弧度的四元数 (w, x, y, z)。"""
    h = angle * 0.5
    s = math.sin(h)
    return (math.cos(h), axis[0] * s, axis[1] * s, axis[2] * s)


def _q_mul(a: Quat, b: Quat) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _q_normalize(q: Quat) -> Quat:
    w, x, y, z = q
    n = math.sqrt(w * w + x * x + y * y + z * z) or 1.0
    return (w / n, x / n, y / n, z / n)


def _q_slerp(a: Quat, b: Quat, t: float) -> Quat:
    """沿最短弧从 a 球面插值到 b（t=0 → a，t=1 → b）。"""
    dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if dot < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        dot = -dot
    if dot > 0.9995:
        # 夹角很小时直接用线性插值再归一化，避免除零
        return _q_normalize((
            a[0] + (b[0] - a[0]) * t,
            a[1] + (b[1] - a[1]) * t,
            a[2] + (b[2] - a[2]) * t,
            a[3] + (b[3] - a[3]) * t,
        ))
    theta = math.acos(min(1.0, dot))
    sin_t = math.sin(theta)
    wa = math.sin((1.0 - t) * theta) / sin_t
    wb = math.sin(t * theta) / sin_t
    return _q_normalize((
        a[0] * wa + b[0] * wb,
        a[1] * wa + b[1] * wb,
        a[2] * wa + b[2] * wb,
        a[3] * wa + b[3] * wb,
    ))


def _q_angle(a: Quat, b: Quat) -> float:
    """两个姿态之间的夹角（弧度）。"""
    dot = abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3])
    return 2.0 * math.acos(min(1.0, dot))


def _q_matrix(q: Quat) -> Tuple[float, ...]:
    """四元数 → 3x3 旋转矩阵（行主序），把世界坐标转到相机坐标。"""
    w, x, y, z = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy),
        2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx),
        2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy),
    )


# 初始视角：偏航 -0.62、俯仰 0.42（与旧版固定初始视角一致）
VIEW_YAW = -0.62
VIEW_PITCH = 0.42
INITIAL_Q: Quat = _q_mul(
    _q_from_axis(AXIS_X, VIEW_PITCH),
    _q_from_axis(AXIS_Y, VIEW_YAW),
)


def _shade(hex_color: str, factor: float) -> str:
    r = min(255, int(int(hex_color[1:3], 16) * factor))
    g = min(255, int(int(hex_color[3:5], 16) * factor))
    b = min(255, int(int(hex_color[5:7], 16) * factor))
    return f'#{r:02x}{g:02x}{b:02x}'


def _readable_fg(hex_color: str) -> str:
    """在给定背景色上选黑或白作为文字颜色。"""
    r = int(hex_color[1:3], 16)
    g = int(hex_color[3:5], 16)
    b = int(hex_color[5:7], 16)
    return '#111111' if 0.299 * r + 0.587 * g + 0.114 * b > 140 else '#ffffff'


def _blend(c1: str, c2: str, t: float) -> str:
    """把颜色 c1 向 c2 混合 t（0..1）。"""
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    return '#%02x%02x%02x' % (
        int(round(r1 + (r2 - r1) * t)),
        int(round(g1 + (g2 - g1) * t)),
        int(round(b1 + (b2 - b1) * t)),
    )


def _raise_timer_resolution() -> bool:
    """Windows 下把系统定时器精度调到 1ms，否则 tkinter 的 after 最小间隔约 15ms，动画发顿。"""
    if os.name != 'nt':
        return False
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
        return True
    except Exception:
        return False


def _point_in_poly(x: float, y: float, poly: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _rounded_rect(half: float, radius: float, segments: int) -> List[Tuple[float, float]]:
    """以原点为中心的圆角矩形轮廓（逆时针，贴纸局部坐标）。"""
    pts: List[Tuple[float, float]] = []
    inner = half - radius
    corners = (
        (inner, inner, 0.0),
        (-inner, inner, 90.0),
        (-inner, -inner, 180.0),
        (inner, -inner, 270.0),
    )
    for cx, cy, start in corners:
        for i in range(segments + 1):
            ang = math.radians(start + 90.0 * i / segments)
            pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return pts


STICKER_OUTLINE = _rounded_rect(STICKER_HALF, STICKER_RADIUS, CORNER_SEGMENTS)

_BG_CACHE: Dict[Tuple[int, int, int], Image.Image] = {}


def _hex_rgb(color: str) -> Tuple[int, int, int]:
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))


def _background(w: int, h: int, ss: int) -> Image.Image:
    """竖直渐变背景（带缓存）。浅色背景让深色的魔方本体轮廓更醒目。"""
    key = (w, h, ss)
    cached = _BG_CACHE.get(key)
    if cached is not None:
        return cached
    if len(_BG_CACHE) > 6:
        _BG_CACHE.clear()
    top, bottom = _hex_rgb(BG_TOP), _hex_rgb(BG_BOTTOM)
    span = max(1, h - 1)
    col = Image.new('RGB', (1, h))
    col.putdata([
        tuple(int(top[i] + (bottom[i] - top[i]) * y / span) for i in range(3))
        for y in range(h)
    ])
    img = col.resize((w * ss, h * ss), Image.BILINEAR)
    _BG_CACHE[key] = img
    return img


# ---- 魔方数据模型 ----


class Cube:
    """54 张贴纸：{(小立方体坐标, 法向量): 颜色字母}，颜色字母 = 初始所在面。"""

    def __init__(self) -> None:
        self.stickers: Dict[Tuple[Vector, Vector], str] = {}
        self.reset()

    def reset(self) -> None:
        self.stickers = {}
        for x in (-1, 0, 1):
            for y in (-1, 0, 1):
                for z in (-1, 0, 1):
                    if (x, y, z) == (0, 0, 0):
                        continue
                    pos = (x, y, z)
                    for face, n in FACE_NORMALS.items():
                        if _dot(pos, n) == 1:  # 位于魔方外表面
                            self.stickers[(pos, n)] = face

    def rotate_layer(self, axis: int, index: int, sign: int) -> None:
        """把坐标分量为 index 的那一层，绕 +axis 旋转 sign * 90°。

        与真实魔方一致：转动中层（index == 0）时，该层上的四个中心块也随层转动。
        """
        new = {}
        for (pos, n), color in self.stickers.items():
            if pos[axis] == index:
                new[(_rotate_vec(pos, axis, sign), _rotate_vec(n, axis, sign))] = color
            else:
                new[(pos, n)] = color
        self.stickers = new

    def is_solved(self) -> bool:
        return all(color == NORMAL_TO_FACE[n] for (_, n), color in self.stickers.items())


def _sticker_geometry(pos: Vector, n: Vector) -> Tuple[Point, List[Point]]:
    """返回贴纸的（中心, 圆角轮廓顶点）——世界坐标。"""
    right, up = TANGENTS[n]
    center = tuple(n[i] + (pos[i] - n[i]) * TWO_THIRDS for i in range(3))
    verts = []
    for sx, sy in STICKER_OUTLINE:
        verts.append(tuple(
            center[i] + right[i] * sx + up[i] * sy for i in range(3)
        ))
    return center, verts  # type: ignore[return-value]


def _cell_vertices(center: Point, n: Vector) -> List[Point]:
    """方块整面的四个角（半边长 1/3）：铺满整格，块间缝隙也算进方块里。

    用于鼠标拾取和画深色本体，点到缝隙也会落到相邻方块上。
    """
    right, up = TANGENTS[n]
    h = CELL_HALF
    return [
        tuple(center[i] + right[i] * sx + up[i] * sy for i in range(3))
        for sx, sy in ((-h, -h), (h, -h), (h, h), (-h, h))
    ]  # type: ignore[return-value]


# 每张贴纸的静态几何只算一次（每帧 27 个可见贴纸 × 24 个顶点，现算太浪费）
_GEO_CACHE: Dict[Tuple[Vector, Vector], Tuple[Point, List[Point], List[Point]]] = {}


def _sticker_geo(pos: Vector, n: Vector) -> Tuple[Point, List[Point], List[Point]]:
    key = (pos, n)
    geo = _GEO_CACHE.get(key)
    if geo is None:
        center, verts = _sticker_geometry(pos, n)
        geo = (center, verts, _cell_vertices(center, n))
        _GEO_CACHE[key] = geo
    return geo


def _render_scene(
    stickers: Dict[Tuple[Vector, Vector], str],
    palette: Dict[str, str],
    rot: Sequence[float],
    w: int, h: int, ss: int,
    anim: Optional[dict] = None,
    angle: float = 0.0,
    selected_key: Optional[Tuple[Vector, Vector]] = None,
    selected_strong: bool = False,
    zoom: float = 1.6,
) -> Tuple[Image.Image, List[tuple], Tuple[float, float, float]]:
    """把魔方画成一张抗锯齿的 PIL 图像，返回 (图像, 拾取用多边形, 视图参数)。

    rot 是视角四元数换算的 3x3 旋转矩阵（行主序，世界 → 相机），所以视角可
    任意方向连续转 360°。selected_key 指定的贴纸会高亮（selected_strong 时
    提亮底色 + 白边蓝线，用于自定义打乱标记正在改色的格子）。

    性能要点：几何坐标缓存；深色本体用"方块整面"铺垫、贴纸只填充不描边；
    只对魔方所在包围盒超采样再贴回 1x 背景渐变。主画面与背面小窗共用。
    """
    ox = w / 2.0
    oy = h / 2.0 + h * 0.015
    focal = min(w, h) * zoom
    view = (ox, oy, focal)

    m0, m1, m2, m3, m4, m5, m6, m7, m8 = rot
    cam_d = CAM_D
    rot_about = _rotate_about
    moving = anim is not None
    axis = anim['axis'] if moving else -1
    index = anim['index'] if moving else 0

    def project(v: Point) -> Tuple[float, float]:
        vx, vy, vz = v
        x = m0 * vx + m1 * vy + m2 * vz
        y = m3 * vx + m4 * vy + m5 * vz
        z = m6 * vx + m7 * vy + m8 * vz
        denom = max(0.1, cam_d - z)
        return (ox + focal * x / denom, oy - focal * y / denom)

    draw: List[tuple] = []
    append = draw.append
    for (pos, n), color in stickers.items():
        center, verts, cell = _sticker_geo(pos, n)
        if moving and pos[axis] == index:
            center = rot_about(center, axis, angle)
            verts = [rot_about(v, axis, angle) for v in verts]
            cell = [rot_about(v, axis, angle) for v in cell]
            n_now: Sequence[float] = rot_about(n, axis, angle)
        else:
            n_now = n

        # 贴纸中心 / 法向 -> 相机空间
        cx_w, cy_w, cz_w = center
        cxw = m0 * cx_w + m1 * cy_w + m2 * cz_w
        cyw = m3 * cx_w + m4 * cy_w + m5 * cz_w
        czw = m6 * cx_w + m7 * cy_w + m8 * cz_w
        nx_w, ny_w, nz_w = n_now
        nx = m0 * nx_w + m1 * ny_w + m2 * nz_w
        ny = m3 * nx_w + m4 * ny_w + m5 * nz_w
        nz = m6 * nx_w + m7 * ny_w + m8 * nz_w

        # 背面剔除：法向与「相机 - 贴纸中心」同向才可见
        if nx * -cxw + ny * -cyw + nz * (cam_d - czw) <= 0:
            continue

        append((czw, [project(v) for v in verts], color, (nx, ny, nz), pos, n,
                center, [project(v) for v in cell]))

    # 画家算法：远的先画
    draw.sort(key=lambda item: item[0])

    polys = [
        (item[7], item[0], item[4], item[5], item[6])
        for item in draw
    ]
    bg1 = _background(w, h, 1)
    if not draw:
        return bg1.copy(), polys, view

    # 只把魔方所在的包围盒拿出来做超采样：背景直接用按最近邻放大的 1x 渐变，
    # 降采样（盒式滤波）后刚好还原成原渐变，不会出现色差。
    pad = 6.0
    min_x = min(min(p[0] for p in item[7]) for item in draw) - pad
    min_y = min(min(p[1] for p in item[7]) for item in draw) - pad
    max_x = max(max(p[0] for p in item[7]) for item in draw) + pad
    max_y = max(max(p[1] for p in item[7]) for item in draw) + pad
    x0 = max(0, int(math.floor(min_x)))
    y0 = max(0, int(math.floor(min_y)))
    x1 = min(w, int(math.ceil(max_x)))
    y1 = min(h, int(math.ceil(max_y)))
    if x1 <= x0 or y1 <= y0:
        return bg1.copy(), polys, view
    cw, ch = x1 - x0, y1 - y0
    crop = bg1.crop((x0, y0, x1, y1))
    layer = crop.resize((cw * ss, ch * ss), Image.NEAREST) if ss > 1 else crop.copy()
    d = ImageDraw.Draw(layer)
    for _depth, pts, color, n_cam, pos, n, _center, cell_pts in draw:
        # 1) 方块本体（深色）：铺满整个单元，贴纸之间的缝隙就露出这个颜色
        d.polygon([((x - x0) * ss, (y - y0) * ss) for x, y in cell_pts], fill=BODY)
        # 2) 圆角贴纸（只填充，最快路径）
        light = max(0.0, _dot(n_cam, LIGHT))
        fill = _shade(palette[color], 0.70 + 0.30 * light)
        selected = selected_key is not None and (pos, n) == selected_key
        if selected and selected_strong:
            fill = _blend(fill, '#ffffff', 0.38)   # 选中格子整体提亮
        ring = [((x - x0) * ss, (y - y0) * ss) for x, y in pts]
        d.polygon(ring, fill=fill)
        # 选中提示：普通模式描一圈蓝边；自定义打乱时再加白色外圈并提亮，避免选错格子
        if selected:
            ring.append(ring[0])
            if selected_strong:
                d.line(ring, fill='#ffffff', width=6 * ss, joint='curve')
                d.line(ring, fill=SELECT_COLOR, width=4 * ss, joint='curve')
            else:
                d.line(ring, fill=SELECT_COLOR, width=2 * ss, joint='curve')

    # 超采样降采样（box filter），得到平滑边缘，再贴回 1x 背景
    small = layer.reduce(ss) if ss > 1 else layer
    out = bg1.copy()
    out.paste(small, (x0, y0))
    return out, polys, view


# ---- 自定义状态：合法状态校验 ----

# 角块位置 → 按标准顺序排列的三个面法向（U/D 面在前）
CORNER_TRIPLES: Dict[Vector, Tuple[Vector, Vector, Vector]] = {
    (1, 1, 1): ((0, 1, 0), (1, 0, 0), (0, 0, 1)),     # URF
    (-1, 1, 1): ((0, 1, 0), (0, 0, 1), (-1, 0, 0)),   # UFL
    (-1, 1, -1): ((0, 1, 0), (-1, 0, 0), (0, 0, -1)),  # ULB
    (1, 1, -1): ((0, 1, 0), (0, 0, -1), (1, 0, 0)),   # UBR
    (1, -1, 1): ((0, -1, 0), (0, 0, 1), (1, 0, 0)),   # DFR
    (-1, -1, 1): ((0, -1, 0), (-1, 0, 0), (0, 0, 1)),  # DLF
    (-1, -1, -1): ((0, -1, 0), (0, 0, -1), (-1, 0, 0)),  # DBL
    (1, -1, -1): ((0, -1, 0), (1, 0, 0), (0, 0, -1)),  # DRB
}

# 棱块位置 → 按标准顺序排列的两个面法向（U/D 面或 F/B 面在前）
EDGE_PAIRS: Dict[Vector, Tuple[Vector, Vector]] = {
    (1, 1, 0): ((0, 1, 0), (1, 0, 0)),      # UR
    (0, 1, 1): ((0, 1, 0), (0, 0, 1)),      # UF
    (-1, 1, 0): ((0, 1, 0), (-1, 0, 0)),    # UL
    (0, 1, -1): ((0, 1, 0), (0, 0, -1)),    # UB
    (1, -1, 0): ((0, -1, 0), (1, 0, 0)),    # DR
    (0, -1, 1): ((0, -1, 0), (0, 0, 1)),    # DF
    (-1, -1, 0): ((0, -1, 0), (-1, 0, 0)),  # DL
    (0, -1, -1): ((0, -1, 0), (0, 0, -1)),  # DB
    (1, 0, 1): ((0, 0, 1), (1, 0, 0)),      # FR
    (-1, 0, 1): ((0, 0, 1), (-1, 0, 0)),    # FL
    (-1, 0, -1): ((0, 0, -1), (-1, 0, 0)),  # BL
    (1, 0, -1): ((0, 0, -1), (1, 0, 0)),    # BR
}

_VALID_CORNER_KEYS: Dict[frozenset, int] = {}
_VALID_EDGE_KEYS: Dict[frozenset, int] = {}
for _pos, _ns in CORNER_TRIPLES.items():
    _VALID_CORNER_KEYS[frozenset(NORMAL_TO_FACE[n] for n in _ns)] = len(_VALID_CORNER_KEYS)
for _pos, _ns in EDGE_PAIRS.items():
    _VALID_EDGE_KEYS[frozenset(NORMAL_TO_FACE[n] for n in _ns)] = len(_VALID_EDGE_KEYS)


def _permutation_parity(values: Sequence[int]) -> int:
    inv = 0
    n = len(values)
    for i in range(n):
        vi = values[i]
        for j in range(i + 1, n):
            if vi > values[j]:
                inv += 1
    return inv & 1


def validate_cube_state(stickers: Dict[Tuple[Vector, Vector], str]) -> Optional[str]:
    """校验一个贴纸配置是否是真实可达的魔方状态。

    合法返回 None，否则返回中文原因。
    """
    if len(stickers) != 54:
        return '贴纸数量不为 54'

    for face, n in FACE_NORMALS.items():
        if stickers.get((n, n)) != face:
            return '中心块被改动，无法构成合法魔方状态'

    # 角块：颜色组合唯一、不重复；扭转和 mod 3 == 0
    corner_perm: List[int] = []
    used = set()
    twist = 0
    for pos, ns in CORNER_TRIPLES.items():
        cols = [stickers.get((pos, n)) for n in ns]
        if any(c not in FACE_NORMALS for c in cols):
            return '存在无效的贴纸颜色'
        key = frozenset(cols)  # type: ignore[arg-type]
        if key not in _VALID_CORNER_KEYS:
            return '存在不可能的角块配色（颜色重复或包含相对色）'
        idx = _VALID_CORNER_KEYS[key]
        if idx in used:
            return '存在重复的角块（缺少另一个角块）'
        used.add(idx)
        corner_perm.append(idx)
        for i, c in enumerate(cols):
            if c in ('U', 'D'):
                twist += i
                break
    if twist % 3 != 0:
        return '角块朝向不合法：有角块被单独扭转'

    # 棱块：颜色组合唯一、不重复；翻转和 mod 2 == 0
    edge_perm: List[int] = []
    used_e = set()
    flip = 0
    for pos, ns in EDGE_PAIRS.items():
        cols = [stickers.get((pos, n)) for n in ns]
        if any(c not in FACE_NORMALS for c in cols):
            return '存在无效的贴纸颜色'
        key = frozenset(cols)  # type: ignore[arg-type]
        if key not in _VALID_EDGE_KEYS:
            return '存在不可能的棱块配色（颜色重复或包含相对色）'
        idx = _VALID_EDGE_KEYS[key]
        if idx in used_e:
            return '存在重复的棱块（缺少另一个棱块）'
        used_e.add(idx)
        edge_perm.append(idx)

        # 朝向：位置参考面（棱块在 U/D 层取 U/D 面，在中层取 F/B 面，即 ns[0]）
        # 与棱块参考色（棱块有 U/D 色取 U/D，否则取 F/B）是否落在参考面上
        if 'U' in cols:
            ref_color = 'U'
        elif 'D' in cols:
            ref_color = 'D'
        elif 'F' in cols:
            ref_color = 'F'
        else:
            ref_color = 'B'
        for n in ns:
            if stickers[(pos, n)] == ref_color:
                if n != ns[0]:        # 参考色不在位置的参考面上 → 翻转
                    flip += 1
                break
    if flip % 2 != 0:
        return '棱块朝向不合法：有棱块被单独翻转'

    if _permutation_parity(corner_perm) != _permutation_parity(edge_perm):
        return '角块与棱块的排列奇偶性不一致（相当于只交换了两个块）'

    return None


# 24 个魔方整体旋转（右手系坐标轴置换）
_AXIS_DIRS: Tuple[Vector, ...] = (
    (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1),
)


def _build_rotations() -> List[Tuple[Vector, Vector, Vector]]:
    rots: List[Tuple[Vector, Vector, Vector]] = []
    for ex in _AXIS_DIRS:
        for ey in _AXIS_DIRS:
            if _dot(ex, ey) == 0:
                rots.append((ex, ey, _cross(ex, ey)))
    return rots


CUBE_ROTATIONS = _build_rotations()


def _apply_rotation(v: Vector, rot: Tuple[Vector, Vector, Vector]) -> Vector:
    ex, ey, ez = rot
    x, y, z = v
    return (
        ex[0] * x + ey[0] * y + ez[0] * z,
        ex[1] * x + ey[1] * y + ez[1] * z,
        ex[2] * x + ey[2] * y + ez[2] * z,
    )


def normalize_centers(
    stickers: Dict[Tuple[Vector, Vector], str]
) -> Optional[Dict[Tuple[Vector, Vector], str]]:
    """把中心块转回标准位置（相当于把魔方整体转个方向拿正）。

    转动中层后中心块会跟着换位，此时整体旋转魔方就能让六个中心块各归各位，
    得到一个与原来等价的标准状态。找不到合适的旋转时返回 None。
    """
    for rot in CUBE_ROTATIONS:
        new: Dict[Tuple[Vector, Vector], str] = {}
        for (pos, n), color in stickers.items():
            new[(_apply_rotation(pos, rot), _apply_rotation(n, rot))] = color
        if all(new.get((n, n)) == face for face, n in FACE_NORMALS.items()):
            return new
    return None


# ---- 拆装模型：魔方 = 8 个角块 + 12 个棱块；每个零件可以装到任意同类位置、扭转朝向 ----

CORNER_POSITIONS: List[Vector] = list(CORNER_TRIPLES.keys())
EDGE_POSITIONS: List[Vector] = list(EDGE_PAIRS.keys())
ALL_SLOTS: List[Vector] = CORNER_POSITIONS + EDGE_POSITIONS

# 零件（以其复原时所在位置命名）的三个/两个颜色，顺序与 CORNER_TRIPLES / EDGE_PAIRS 一致
PIECE_FACES: Dict[Vector, Tuple[str, ...]] = {
    pos: tuple(NORMAL_TO_FACE[n] for n in ns) for pos, ns in CORNER_TRIPLES.items()
}
PIECE_FACES.update({
    pos: tuple(NORMAL_TO_FACE[n] for n in ns) for pos, ns in EDGE_PAIRS.items()
})


def build_piece_stickers(
    slots: Dict[Vector, Optional[Tuple[Vector, int]]],
) -> Dict[Tuple[Vector, Vector], str]:
    """按装配表生成贴纸。

    slots: {位置: (零件, 朝向) 或 None}；朝向 0 为装上后颜色与位置对齐。
    """
    stickers: Dict[Tuple[Vector, Vector], str] = {}
    for face, n in FACE_NORMALS.items():
        stickers[(n, n)] = face
    for positions, triples in ((CORNER_POSITIONS, CORNER_TRIPLES), (EDGE_POSITIONS, EDGE_PAIRS)):
        for pos in positions:
            entry = slots.get(pos)
            if entry is None:
                continue
            piece, twist = entry
            pcs = PIECE_FACES[piece]
            ns = triples[pos]
            k = len(ns)
            for i, n in enumerate(ns):
                stickers[(pos, n)] = pcs[(i - twist) % k]
    return stickers


def piece_slots_from_stickers(
    stickers: Dict[Tuple[Vector, Vector], str]
) -> Optional[Dict[Vector, Tuple[Vector, int]]]:
    """把一套贴纸状态拆成零件装配表；颜色组合不合法时返回 None。"""
    slots: Dict[Vector, Tuple[Vector, int]] = {}
    groups = (
        (CORNER_POSITIONS, CORNER_TRIPLES, _VALID_CORNER_KEYS),
        (EDGE_POSITIONS, EDGE_PAIRS, _VALID_EDGE_KEYS),
    )
    for positions, triples, keymap in groups:
        for pos in positions:
            ns = triples[pos]
            cols = [stickers.get((pos, n)) for n in ns]
            if any(c not in FACE_NORMALS for c in cols):
                return None
            key = frozenset(cols)  # type: ignore[arg-type]
            if key not in keymap:
                return None
            piece = positions[keymap[key]]
            pcs = PIECE_FACES[piece]
            k = len(ns)
            twist = -1
            for t in range(k):
                if all(cols[i] == pcs[(i - t) % k] for i in range(k)):
                    twist = t
                    break
            if twist < 0:
                return None
            slots[pos] = (piece, twist)
    return slots


def fix_piece_slots(
    slots: Dict[Vector, Optional[Tuple[Vector, int]]]
) -> Optional[Dict[Vector, Optional[Tuple[Vector, int]]]]:
    """"自动修正"：只调整最少的块（扭转 1 个角块 / 翻转 1 个棱块 / 对调 2 个棱块），
    把任意完整装配改成真实可达的状态。已完整且合法的输入原样返回。"""
    if any(slots.get(p) is None for p in ALL_SLOTS):
        return None
    if (len({slots[p][0] for p in CORNER_POSITIONS}) != 8
            or len({slots[p][0] for p in EDGE_POSITIONS}) != 12):
        return None
    fixed: Dict[Vector, Optional[Tuple[Vector, int]]] = {p: slots[p] for p in ALL_SLOTS}

    twist_sum = sum(fixed[p][1] for p in CORNER_POSITIONS) % 3  # type: ignore[index]
    if twist_sum:
        p = CORNER_POSITIONS[0]
        piece, t = fixed[p]  # type: ignore[misc]
        fixed[p] = (piece, (t - twist_sum) % 3)

    flip_sum = sum(fixed[p][1] for p in EDGE_POSITIONS) % 2  # type: ignore[index]
    if flip_sum:
        p = EDGE_POSITIONS[0]
        piece, t = fixed[p]  # type: ignore[misc]
        fixed[p] = (piece, (t + 1) % 2)

    cperm = [CORNER_POSITIONS.index(fixed[p][0]) for p in CORNER_POSITIONS]  # type: ignore[index]
    eperm = [EDGE_POSITIONS.index(fixed[p][0]) for p in EDGE_POSITIONS]  # type: ignore[index]
    if _permutation_parity(cperm) != _permutation_parity(eperm):
        a, b = EDGE_POSITIONS[0], EDGE_POSITIONS[1]
        fixed[a], fixed[b] = fixed[b], fixed[a]
    return fixed


# ---- 3D 界面 ----

FONT = 'Microsoft YaHei UI'


def _mk_button(parent: tk.Widget, text: str, command, bg: str, fg: str,
               active_bg: str, active_fg: Optional[str] = None,
               size: int = 9, bold: bool = False, **kw) -> tk.Button:
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground=active_bg, activeforeground=active_fg or fg,
        relief='flat', bd=0, cursor='hand2',
        font=(FONT, size) if not bold else (FONT, size, 'bold'), **kw)


def _mk_label(parent: tk.Widget, text: str, bg: str, fg: str,
              size: int = 9, **kw) -> tk.Label:
    return tk.Label(parent, text=text, bg=bg, fg=fg, font=(FONT, size), **kw)


def _destroy(win: Optional[tk.Widget]) -> None:
    if win is not None:
        try:
            win.destroy()
        except tk.TclError:
            pass


class Cube3D:
    def __init__(self) -> None:
        _raise_timer_resolution()      # 让 after 定时器达到毫秒级精度，动画更顺
        self.root = tk.Tk()
        self.root.title('3x3 魔方 · 3D')
        self.root.configure(bg=BG)
        self.root.geometry('700x740')
        self.root.minsize(520, 560)

        self.cube = Cube()
        self.palette: Dict[str, str] = dict(DEFAULT_PALETTE)
        self.steps = 0                  # 从当前状态起已经转了多少步

        # 视角：四元数 q（当前渲染）/ q_target（拖动设定的目标），rot 是 q 的 3x3 矩阵
        self.q: Quat = INITIAL_Q
        self.q_target: Quat = INITIAL_Q
        self.rot: Tuple[float, ...] = _q_matrix(self.q)
        self.fling = [0.0, 0.0]
        self._vel = (0.0, 0.0)
        self._last_tick = time.perf_counter()

        # 右下角"背面"小窗：固定显示主视角的背面（主视角看 U/F/R，小窗看 D/B/L）
        self.back_polys: List[tuple] = []
        self._back_photo: Optional[ImageTk.PhotoImage] = None
        self._back_size: Tuple[int, int] = (0, 0)

        self.anim: Optional[dict] = None
        self._looping = False
        self.view: Tuple[float, float, float] = (0.0, 0.0, 1.0)
        self.polys: List[tuple] = []

        # 指针状态：mode 为 None / 'pending'（按住贴纸待判定方向）/ 'orbit' / 'paint'
        self.mode: Optional[str] = None
        self.press_xy: Optional[Tuple[int, int]] = None
        self.last_xy: Optional[Tuple[int, int]] = None
        self.hit: Optional[tuple] = None

        self._photo: Optional[ImageTk.PhotoImage] = None
        self._photo_size: Tuple[int, int] = (0, 0)
        self._hint_key: Optional[Tuple[int, bool]] = None

        # 存点（内存快照，不落盘）
        self.points: List[dict] = []
        self.points_win: Optional[tk.Toplevel] = None
        self.points_body: Optional[tk.Frame] = None

        # 自定义打乱：在主画面上直接点贴纸改色
        self.paint_mode = False
        self.paint_backup: Optional[Tuple[Dict[Tuple[Vector, Vector], str], int]] = None
        self.paint_popup: Optional[tk.Toplevel] = None
        self.paint_popup_key: Optional[Tuple[Vector, Vector]] = None

        self._notify_text: Optional[str] = None
        self._notify_job: Optional[str] = None

        self._build()
        self._bind()
        self.redraw()

    # -- 界面 ---------------------------------------------------------------

    def _build(self) -> None:
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(side='top', fill='both', expand=True)

        # 右下角的"背面"小窗：盖在主画布上，随窗口缩放自动贴边；固定视角不可拖动
        self.back = tk.Canvas(self.canvas, width=BACK_PANEL, height=BACK_PANEL,
                              bg=BG_BOTTOM, highlightthickness=1,
                              highlightbackground='#8fa1bb', bd=0)
        self.back.place(relx=1.0, rely=1.0, anchor='se', x=-12, y=-12)

        panel = tk.Frame(self.root, bg=BG)
        panel.pack(side='bottom', fill='x', padx=12, pady=(0, 10))
        left = tk.Frame(panel, bg=BG)
        left.pack(side='left')
        self.status = _mk_label(panel, '', BG, HINT_FG, 10)
        self.status.pack(side='right')

        def mk(text: str, cmd) -> tk.Button:
            return _mk_button(left, text, cmd, BTN_BG, BTN_FG, BTN_ACTIVE, 'white',
                              10, padx=13, pady=6)

        mk('打乱', self.scramble).pack(side='left', padx=(0, 7))
        mk('重置', self.reset_cube).pack(side='left', padx=(0, 7))
        self.btn_paint = mk('自定义打乱', self._paint_toggle)
        self.btn_paint.pack(side='left', padx=(0, 7))
        # 以下两个按钮只在自定义打乱模式下出现
        self.btn_fix = mk('自动修正', self._paint_autofix)
        self.btn_cancel = mk('取消', self._paint_cancel)
        self.btn_save = mk('存点', self.save_point)
        self.btn_save.pack(side='left', padx=(0, 7))
        self.btn_points = mk('回到存点', self.open_points)
        self.btn_points.pack(side='left', padx=(0, 7))

    def _bind(self) -> None:
        self.canvas.bind('<Configure>', lambda _e: self.redraw())
        self.canvas.bind('<Button-1>', self._on_press)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Button-3>', self._on_right_press)
        self.canvas.bind('<B3-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-3>', self._on_release)

        self.root.bind('<Escape>', lambda _e: self._close_color_popup())

        # 背面小窗：固定视角，仅在自定义打乱模式下可点击贴纸改色
        self.back.bind('<Button-1>', self._on_back_click)
        self.back.bind('<Configure>', lambda _e: self._render_back())

    # -- 视角变换 -----------------------------------------------------------

    def _camera(self, p: Point) -> Point:
        """把魔方坐标转到当前相机空间（用 self.rot 旋转矩阵）。"""
        m = self.rot
        x, y, z = p
        return (
            m[0] * x + m[1] * y + m[2] * z,
            m[3] * x + m[4] * y + m[5] * z,
            m[6] * x + m[7] * y + m[8] * z,
        )

    def _project(self, p: Point) -> Tuple[float, float]:
        cx, cy, focal = self.view
        denom = CAM_D - p[2]
        if denom < 0.1:
            denom = 0.1
        return (cx + focal * p[0] / denom, cy - focal * p[1] / denom)

    def _orbit_rotate(self, d_yaw: float, d_pitch: float) -> None:
        """在相机空间把目标姿态绕屏幕竖轴/横轴旋转任意角度。

        直接左乘增量旋转（不再用受限的 yaw/pitch 欧拉角），因此可以朝任意方向
        连续旋转整圈，不会在顶部/底部卡住。
        """
        delta = _q_mul(_q_from_axis(AXIS_Y, d_yaw), _q_from_axis(AXIS_X, d_pitch))
        self.q_target = _q_normalize(_q_mul(delta, self.q_target))

    # -- 右下角"背面"小窗 --------------------------------------------------

    @staticmethod
    def _back_matrix(rot: Sequence[float]) -> Tuple[float, ...]:
        """背面小窗的视角矩阵：把主视角绕相机竖轴转 180°（正对主视角的背面）。

        对应矩阵就是把相机空间 x、z 两行取反，因此主视角无论转到什么姿态，
        小窗永远显示它正对面的那一面。
        """
        m0, m1, m2, m3, m4, m5, m6, m7, m8 = rot
        return (-m0, -m1, -m2, m3, m4, m5, -m6, -m7, -m8)

    def _anim_state(self) -> Tuple[Optional[dict], float]:
        """当前转层动画（含缓动后的角度）。redraw / 背面小窗共用。"""
        anim = self.anim
        if anim is None:
            return None, 0.0
        t = (time.perf_counter() - anim['start']) / anim['duration']
        t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        # easeInOutCubic：起止柔和，中段较快
        eased = 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2
        return anim, math.radians(90.0) * anim['sign'] * eased

    def _render_back(self, quality: Optional[int] = None) -> None:
        cv = self.back
        w = cv.winfo_width()
        h = cv.winfo_height()
        if w < 20 or h < 20:
            w, h = BACK_PANEL, BACK_PANEL
        anim, angle = self._anim_state()
        rot = self._back_matrix(self.rot)
        if quality is None:
            busy = self.anim is not None or self._view_busy()
            quality = SS_FAST if busy else SS_IDLE
        # 自定义打乱时，小窗里正在改色的格子同样高亮
        sel = self.paint_popup_key if self.paint_mode else None
        out, polys, _view = _render_scene(
            self.cube.stickers, self.palette, rot, w, h, quality,
            anim=anim, angle=angle, selected_key=sel, selected_strong=sel is not None,
            zoom=BACK_ZOOM,
        )
        self.back_polys = polys
        if self._back_photo is None or self._back_size != (w, h):
            self._back_photo = ImageTk.PhotoImage(out)
            self._back_size = (w, h)
            cv.delete('all')
            cv.create_image(0, 0, anchor='nw', image=self._back_photo)
            cv.create_text(7, 6, anchor='nw', text='背面视图',
                           fill=HINT_FG, font=(FONT, 8), tags='cap')
            cv.tag_raise('cap')
        else:
            self._back_photo.paste(out)
            cv.tag_raise('cap')

    # -- 帧循环（转动动画 + 视角阻尼 + 惯性） -------------------------------

    def _view_busy(self) -> bool:
        return (
            _q_angle(self.q, self.q_target) > 5e-4
            or abs(self.fling[0]) > 1e-4
            or abs(self.fling[1]) > 1e-4
        )

    def _ensure_loop(self) -> None:
        if not self._looping:
            self._looping = True
            self._last_tick = time.perf_counter()
            self.root.after(FRAME_MS, self._tick)

    def _tick(self) -> None:
        try:
            frame_start = time.perf_counter()
            dt = frame_start - self._last_tick
            self._last_tick = frame_start
            if dt > 0.06:
                dt = 0.06
            if dt < 0.0:
                dt = 0.0

            # 1) 转层动画到点：把 90° 旋转写入数据
            if self.anim is not None and frame_start - self.anim['start'] >= self.anim['duration']:
                anim = self.anim
                self.anim = None
                self.cube.rotate_layer(anim['axis'], anim['index'], anim['sign'])
                self.steps += 1

            # 2) 松手后的轻微惯性（拖动视角松手时产生的旋转速度，逐帧衰减）
            if abs(self.fling[0]) > 1e-4 or abs(self.fling[1]) > 1e-4:
                self._orbit_rotate(self.fling[0], self.fling[1])
                self.fling[0] *= FLING_KEEP
                self.fling[1] *= FLING_KEEP

            # 3) 球面插值让当前姿态平滑追上目标姿态（按帧间隔归一化，帧率变了手感不变）
            k = 1.0 - (1.0 - ORBIT_DAMPING) ** (dt * 100.0) if dt > 0 else ORBIT_DAMPING
            if _q_angle(self.q, self.q_target) > 5e-4:
                self.q = _q_slerp(self.q, self.q_target, k)

            busy = self.anim is not None or self._view_busy()
            if not busy and self.q != self.q_target:
                self.q = self.q_target      # 收敛后对齐，避免残留极小偏差
            self.redraw(SS_FAST if busy else SS_IDLE)

            if busy:
                # 按帧预算排下一帧：绘制耗时长时立刻画下一帧，不再多等
                spent_ms = (time.perf_counter() - frame_start) * 1000.0
                delay = max(1, int(round(FRAME_MS - spent_ms)))
                self.root.after(delay, self._tick)
            else:
                self._looping = False
        except tk.TclError:  # 窗口已关闭
            self._looping = False

    # -- 绘制（Pillow 超采样抗锯齿） ---------------------------------------

    def redraw(self, quality: Optional[int] = None) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w < 30 or h < 30:
            return

        if quality is None:
            busy = self.anim is not None or self._view_busy()
            quality = SS_FAST if busy else SS_IDLE

        anim, angle = self._anim_state()

        selected_key = None
        selected_strong = False
        if self.mode == 'pending' and self.hit is not None:
            selected_key = (self.hit[2], self.hit[3])
        elif self.paint_mode:
            # 自定义打乱：按住贴纸或颜色面板打开期间，高亮当前格子
            if self.mode == 'paint' and self.hit is not None:
                selected_key = (self.hit[2], self.hit[3])
            elif self.paint_popup_key is not None:
                selected_key = self.paint_popup_key
            selected_strong = selected_key is not None

        self.rot = _q_matrix(self.q)
        out, polys, view = _render_scene(
            self.cube.stickers, self.palette, self.rot,
            w, h, quality, anim=anim, angle=angle,
            selected_key=selected_key, selected_strong=selected_strong,
        )
        self.view = view
        self.polys = polys

        if self._photo is None or self._photo_size != (w, h):
            self._photo = ImageTk.PhotoImage(out)
            self._photo_size = (w, h)
            self.canvas.delete('scene')
            self.canvas.create_image(0, 0, anchor='nw', image=self._photo, tags='scene')
            self.canvas.tag_lower('scene')
        else:
            self._photo.paste(out)

        self._redraw_hint()
        self._render_back(quality)
        self._update_status()

    def _redraw_hint(self) -> None:
        h = self.canvas.winfo_height()
        key = (h, self.paint_mode)
        if self._hint_key == key and self.canvas.find_withtag('hint'):
            self.canvas.tag_raise('hint')
            return
        self._hint_key = key
        self.canvas.delete('hint')
        if self.paint_mode:
            text = '自定义打乱：点贴纸选颜色 · 拖动空白/右键 360° 转视角 · 背面小窗也能点'
        else:
            text = '拖方块→转层 · 拖空白/右键→360° 转视角 · 右下角看背面'
        self.canvas.create_text(
            14, h - 10, anchor='sw', text=text,
            fill=HINT_FG, font=(FONT, 9), tags='hint',
        )

    def _update_status(self) -> None:
        if self._notify_text is not None:
            return
        if self.paint_mode:
            error = validate_cube_state(self.cube.stickers)
            if error is None:
                self.status.config(text='自定义打乱：点贴纸改色 · 当前状态合法', fg=SOLVED_FG)
            else:
                self.status.config(text='自定义打乱：' + error, fg=ERROR_FG)
            return
        solved = self.cube.is_solved()
        if solved:
            self.status.config(text='状态：已复原 ✔', fg=SOLVED_FG)
        else:
            self.status.config(text=f'状态：未复原 · 第 {self.steps} 步', fg=UNSOLVED_FG)

    def _notify(self, text: str, ms: int = 2600) -> None:
        if self._notify_job is not None:
            try:
                self.root.after_cancel(self._notify_job)
            except Exception:
                pass
        self._notify_text = text
        self.status.config(text=text, fg=NOTIFY_FG)
        self._notify_job = self.root.after(ms, self._end_notify)

    def _end_notify(self) -> None:
        self._notify_job = None
        self._notify_text = None
        self._update_status()

    # -- 鼠标交互 -----------------------------------------------------------

    def _hit_test(self, x: float, y: float,
                  polys: Optional[List[tuple]] = None) -> Optional[tuple]:
        """返回最靠前的命中贴纸；默认在主画面里找，也可传入背面小窗的多边形。"""
        best = None
        for item in (self.polys if polys is None else polys):
            if _point_in_poly(x, y, item[0]) and (best is None or item[1] > best[1]):
                best = item
        return best

    def _blocked(self) -> bool:
        """动画中或选色面板开着时拦下新的点击（面板顺带关掉）。"""
        if self.paint_popup is not None:
            self._close_color_popup()
            return True
        return self.anim is not None

    def _reset_pointer(self) -> None:
        self.mode = None
        self.hit = None
        self.press_xy = None
        self._vel = (0.0, 0.0)

    def _on_press(self, event: tk.Event) -> None:
        if self._blocked():
            return
        self.press_xy = self.last_xy = (event.x, event.y)
        self._vel = (0.0, 0.0)
        self.fling[0] = self.fling[1] = 0.0
        hit = self._hit_test(event.x, event.y)
        if hit is None:
            self.mode = 'orbit'      # 点在空白处：旋转视角
            self.hit = None
        elif self.paint_mode:
            # 自定义打乱：轻点贴纸选颜色，拖动了就转视角；按下即高亮当前格子
            self.mode = 'paint'
            self.hit = hit
            self.redraw()
        else:
            self.mode = 'pending'    # 点在贴纸上：等拖动方向再决定转哪层
            self.hit = hit
            self.redraw()            # 画出选中描边

    def _on_right_press(self, event: tk.Event) -> None:
        if self._blocked():
            return
        self.mode = 'orbit'
        self.last_xy = (event.x, event.y)
        self._vel = (0.0, 0.0)
        self.fling[0] = self.fling[1] = 0.0

    def _on_drag(self, event: tk.Event) -> None:
        if self.mode == 'orbit' and self.last_xy is not None:
            dx = event.x - self.last_xy[0]
            dy = event.y - self.last_xy[1]
            self.last_xy = (event.x, event.y)
            # 沿屏幕横轴/竖轴做增量旋转，可无限转圈，没有角度上限
            self._orbit_rotate(dx * 0.0085, dy * 0.0085)
            # 平滑估计拖动速度（用于松手后的惯性）
            self._vel = (
                self._vel[0] * 0.65 + dx * 0.0085 * 0.35,
                self._vel[1] * 0.65 + dy * 0.0085 * 0.35,
            )
            self._ensure_loop()
        elif self.mode == 'pending' and self.press_xy is not None:
            dx = event.x - self.press_xy[0]
            dy = event.y - self.press_xy[1]
            if dx * dx + dy * dy >= DRAG_THRESHOLD_SQ:   # 拖过 8 像素才判定方向
                self._turn_from_drag(dx, dy)
                self.mode = None
        elif self.mode == 'paint' and self.press_xy is not None:
            dx = event.x - self.press_xy[0]
            dy = event.y - self.press_xy[1]
            if dx * dx + dy * dy >= DRAG_THRESHOLD_SQ:   # 拖动了：当作旋转视角
                self.mode = 'orbit'
                self.last_xy = self.press_xy
                self._vel = (0.0, 0.0)
                self.hit = None
                self._on_drag(event)
                self.redraw(SS_FAST)     # 去掉刚才按下时的高亮

    def _on_release(self, event: tk.Event) -> None:
        was_paint_select = self.mode == 'paint'
        if self.mode == 'orbit' and self.anim is None:
            vx, vy = self._vel
            if abs(vx) > 0.004 or abs(vy) > 0.004:
                self.fling[0] = vx * FLING_GAIN
                self.fling[1] = vy * FLING_GAIN
                self._ensure_loop()
        elif was_paint_select and self.paint_mode and self.hit is not None:
            self._popup_for(self.hit, self.canvas, event)
        self._reset_pointer()
        if was_paint_select and self.paint_popup is None:
            self.redraw()        # 没弹出颜色面板（如点到中心块）：清掉按下时的高亮

    def _popup_for(self, hit: tuple, widget: tk.Widget, event: tk.Event) -> None:
        """轻点贴纸：中心块提示固定，其余在鼠标位置弹出选色面板。"""
        pos, n = hit[2], hit[3]
        if pos == n:
            self._notify('中心块颜色固定，不能修改')
            return
        xr = getattr(event, 'x_root', None)
        yr = getattr(event, 'y_root', None)
        if xr is None:
            xr = widget.winfo_rootx() + event.x
        if yr is None:
            yr = widget.winfo_rooty() + event.y
        self._open_color_popup((pos, n), xr, yr)

    # -- 拖动 -> 转动 -------------------------------------------------------

    def _turn_from_drag(self, dx: float, dy: float) -> None:
        """把屏幕上的拖动方向翻译成「转哪一层、往哪个方向转」。"""
        if self.hit is None:
            return
        _, _, pos, n, center = self.hit
        right, up = TANGENTS[n]
        length = math.hypot(dx, dy) or 1.0

        best_t: Optional[Vector] = None
        best_score = -2.0
        for t in (right, _neg(right), up, _neg(up)):
            p0 = self._camera(center)
            p1 = self._camera((center[0] + t[0] * 0.25,
                               center[1] + t[1] * 0.25,
                               center[2] + t[2] * 0.25))
            s0x, s0y = self._project(p0)
            s1x, s1y = self._project(p1)
            sx, sy = s1x - s0x, s1y - s0y
            sl = math.hypot(sx, sy) or 1.0
            score = (dx * sx + dy * sy) / (length * sl)
            if score > best_score:
                best_score, best_t = score, t

        assert best_t is not None
        # 旋转轴 a = n × t：绕 +a 转 90° 时，表面贴纸正好沿 +t 方向移动
        a = _cross(n, best_t)
        axis = 0 if a[0] else (1 if a[1] else 2)
        sign = a[axis]
        self._animate(axis, pos[axis], sign)

    def _animate(self, axis: int, index: int, sign: int) -> None:
        self.anim = {
            'axis': axis,
            'index': index,
            'sign': sign,
            'start': time.perf_counter(),
            'duration': TURN_TIME,
        }
        self._ensure_loop()

    # -- 按钮：打乱 / 重置 --------------------------------------------------

    def scramble(self) -> None:
        if self.anim is not None:
            return
        self._close_color_popup(redraw=False)
        for _ in range(20):
            self.cube.rotate_layer(
                random.randrange(3), random.choice((-1, 1)), random.choice((-1, 1)))
        self.steps = 0
        self._reset_pointer()
        self.redraw()

    def reset_cube(self) -> None:
        if self.anim is not None:
            return
        self._close_color_popup(redraw=False)
        self.cube.reset()
        self.steps = 0
        self._reset_pointer()
        self.redraw()

    # -- 自定义打乱：在主画面上直接点贴纸选颜色 ------------------------------

    def _paint_toggle(self) -> None:
        if self.anim is not None:
            return
        if self.paint_mode:
            self._paint_finish()
        else:
            self._paint_enter()

    def _paint_enter(self) -> None:
        self._close_color_popup(redraw=False)
        self.paint_backup = (dict(self.cube.stickers), self.steps)
        normalized = normalize_centers(dict(self.cube.stickers))
        if normalized is not None:
            self.cube.stickers = normalized
        self._paint_ui(True)
        self.redraw()

    def _paint_ui(self, on: bool) -> None:
        """切换自定义打乱模式的按钮、光标和提示。"""
        self.paint_mode = on
        self._reset_pointer()
        self.btn_paint.config(
            text='完成自定义' if on else '自定义打乱',
            bg='#2e6b4f' if on else BTN_BG,
            activebackground='#3b8a66' if on else BTN_ACTIVE,
        )
        if on:
            # 自定义模式下暂时收起存点类按钮，给「完成/自动修正/取消」和状态文字腾位置
            self.btn_save.pack_forget()
            self.btn_points.pack_forget()
            self.btn_fix.pack(side='left', padx=(0, 7))
            self.btn_cancel.pack(side='left', padx=(0, 7))
        else:
            self.btn_fix.pack_forget()
            self.btn_cancel.pack_forget()
            self.btn_save.pack(side='left', padx=(0, 7))
            self.btn_points.pack(side='left', padx=(0, 7))
        cursor = 'hand2' if on else ''
        self.canvas.config(cursor=cursor)
        self.back.config(cursor=cursor)
        self._hint_key = None

    def _leave_paint(self) -> None:
        """退出自定义模式界面（不动贴纸数据）。"""
        self._close_color_popup(redraw=False)
        self._paint_ui(False)

    def _paint_finish(self) -> None:
        error = validate_cube_state(self.cube.stickers)
        if error is not None:
            self._notify('还不能应用：' + error + '（继续修改，或点「自动修正」）', 3400)
            return
        self._leave_paint()
        self.paint_backup = None
        self.steps = 0
        self.redraw()
        self._notify('已应用自定义打乱，开始复原吧')

    def _paint_cancel(self) -> None:
        self._close_color_popup(redraw=False)
        if self.paint_backup is not None:
            stickers, steps = self.paint_backup
            self.cube.stickers = dict(stickers)
            self.steps = steps
        self.paint_backup = None
        self._leave_paint()
        self.redraw()
        self._notify('已取消自定义打乱')

    def _paint_autofix(self) -> None:
        self._close_color_popup()
        slots = piece_slots_from_stickers(dict(self.cube.stickers))
        if slots is None:
            self._notify('有方块出现了不合理的配色（如重复颜色），先手动改回有效配色', 3400)
            return
        fixed = fix_piece_slots({p: slots[p] for p in ALL_SLOTS})
        if fixed is None:
            self._notify('无法自动修正，请继续手动调整', 3000)
            return
        self.cube.stickers = build_piece_stickers(fixed)
        self._reset_pointer()
        self.redraw()
        self._notify('已自动修正为合法状态，可以应用了')

    def _open_color_popup(self, key: Tuple[Vector, Vector],
                          x_root: int, y_root: int) -> None:
        """在鼠标位置弹出六种颜色，点一种即可给这张贴纸改色；同时高亮这张贴纸。"""
        self._close_color_popup(redraw=False)
        self.paint_popup_key = key
        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.configure(bg=BODY)
        box = tk.Frame(pop, bg=BODY, padx=5, pady=5)
        box.pack()
        _mk_label(box, '选颜色', BODY, '#dfe6f2').pack(side='left', padx=(2, 8))
        for face in ('U', 'D', 'F', 'B', 'R', 'L'):
            color = self.palette[face]
            fg = _readable_fg(color)
            _mk_button(box, COLOR_CHARS[face], lambda f=face: self._apply_paint_color(f),
                       color, fg, color, fg, 10, bold=True, width=2, height=1).pack(side='left', padx=2)
        pop.update_idletasks()
        x = min(max(0, int(x_root) + 10), pop.winfo_screenwidth() - pop.winfo_reqwidth() - 4)
        y = min(max(0, int(y_root) + 12), pop.winfo_screenheight() - pop.winfo_reqheight() - 4)
        pop.geometry(f'+{x}+{y}')
        self.paint_popup = pop
        self.redraw()        # 高亮正在改色的格子（主画面和背面小窗同步）

    def _close_color_popup(self, redraw: bool = True) -> None:
        had = self.paint_popup is not None or self.paint_popup_key is not None
        _destroy(self.paint_popup)
        self.paint_popup = None
        self.paint_popup_key = None
        if redraw and had:
            self.redraw()    # 去掉选中格子的高亮

    def _apply_paint_color(self, face: str) -> None:
        key = self.paint_popup_key
        self._close_color_popup(redraw=False)
        if key is not None and key[0] != key[1]:
            self.cube.stickers[key] = face
        self.redraw()

    def _on_back_click(self, event: tk.Event) -> None:
        """背面小窗固定视角；在自定义模式下也能直接点小窗里的贴纸改色。"""
        if self._blocked() or not self.paint_mode:
            return
        hit = self._hit_test(event.x, event.y, self.back_polys)
        if hit is not None:
            self._popup_for(hit, self.back, event)

    # -- 存点（内存快照，不写文件） ----------------------------------------

    def save_point(self) -> None:
        if self.anim is not None:
            return
        current = dict(self.cube.stickers)
        if (self.points and self.points[-1]['stickers'] == current
                and self.points[-1]['steps'] == self.steps):
            self._notify(f'当前状态已经记录在存点 #{len(self.points)}')
            return
        self.points.append({
            'stickers': current,
            'steps': self.steps,
            'time': time.strftime('%H:%M:%S'),
        })
        self._refresh_points_ui()
        self._notify(f'已记录存点 #{len(self.points)}（第 {self.steps} 步）')

    def open_points(self) -> None:
        if self.points_win is not None and self.points_win.winfo_exists():
            self._refresh_points_ui()
            self.points_win.deiconify()
            self.points_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title('存点列表 · 回到保存时的状态')
        win.configure(bg=BG)
        win.transient(self.root)
        win.protocol('WM_DELETE_WINDOW', self._close_points)
        self.points_win = win

        _mk_label(win, '存点保存在内存里，点「回到这里」即可回到当时的状态。',
                  BG, HINT_FG).pack(anchor='w', padx=14, pady=(12, 8))
        body = tk.Frame(win, bg=BG)
        body.pack(fill='both', expand=True, padx=14, pady=(0, 12))
        self.points_body = body

        self._refresh_points_ui()
        win.update_idletasks()
        w = max(380, win.winfo_reqwidth())
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
        y = self.root.winfo_rooty() + 110
        win.geometry(f'{w}x{win.winfo_reqheight()}+{x}+{y}')

    def _close_points(self) -> None:
        _destroy(self.points_win)
        self.points_win = None
        self.points_body = None

    def _refresh_points_ui(self) -> None:
        body = self.points_body
        if body is None or self.points_win is None:
            return
        try:
            if not self.points_win.winfo_exists():
                return
            for child in body.winfo_children():
                child.destroy()

            if not self.points:
                _mk_label(body, '还没有存点。\n先转几步，再点击底部的「存点」按钮。',
                          BG, HINT_FG, justify='left').pack(anchor='w', pady=6)
                return

            # 最新的存点排在最上面
            for idx in range(len(self.points) - 1, -1, -1):
                snap = self.points[idx]
                row = tk.Frame(body, bg=ROW_BG, padx=8, pady=6)
                row.pack(fill='x', pady=3)
                _mk_label(row, f'#{idx + 1}   {snap["time"]}   第 {snap["steps"]} 步',
                          ROW_BG, TEXT, 10, anchor='w').pack(side='left', padx=(2, 10))
                _mk_button(row, '删除', lambda j=idx: self.delete_point(j),
                           '#f3d9d9', '#a12020', '#e8bcbc', '#5c0f0f',
                           padx=8, pady=3).pack(side='right', padx=(6, 0))
                _mk_button(row, '回到这里', lambda j=idx: self.restore_point(j),
                           '#2e6b4f', 'white', '#3b8a66', 'white',
                           padx=10, pady=3).pack(side='right')
        except tk.TclError:
            pass

    def restore_point(self, index: int) -> None:
        if self.anim is not None:
            return
        if not (0 <= index < len(self.points)):
            return
        snap = self.points[index]
        if self.paint_mode:
            self.paint_backup = None
            self._leave_paint()
        self.cube.stickers = dict(snap['stickers'])
        self.steps = snap['steps']
        self._reset_pointer()
        self.redraw()
        self._notify(f'已回到存点 #{index + 1}（第 {snap["steps"]} 步）')

    def delete_point(self, index: int) -> None:
        if 0 <= index < len(self.points):
            del self.points[index]
            self._refresh_points_ui()


# ---- 自检 ----


def self_check() -> None:
    v = (2, -3, 5)
    for axis in range(3):
        for sign in (1, -1):
            a = _rotate_about(v, axis, math.radians(90) * sign)
            assert all(abs(a[i] - _rotate_vec(v, axis, sign)[i]) < 1e-9 for i in range(3))
    assert len(STICKER_OUTLINE) == 4 * (CORNER_SEGMENTS + 1)

    # 拾取范围（整块方块）要无缝铺满每个面：9 块面积和 = 4；相邻贴纸的缝隙中点也在拾取范围内
    solved_st = dict(Cube().stickers)
    for n in FACE_NORMALS.values():
        right, up = TANGENTS[n]
        area = 0.0
        for pos, nrm in solved_st:
            if nrm == n:
                cell = _cell_vertices(_sticker_geometry(pos, n)[0], n)
                w = max(_dot(p, right) for p in cell) - min(_dot(p, right) for p in cell)
                h = max(_dot(p, up) for p in cell) - min(_dot(p, up) for p in cell)
                assert abs(w - h) < 1e-9
                area += w * h
        assert abs(area - 4.0) < 1e-9
    c0, c1 = _sticker_geometry((0, 0, 1), (0, 0, 1))[0], _sticker_geometry((1, 0, 1), (0, 0, 1))[0]
    mid = ((c0[0] + c1[0]) / 2.0, (c0[1] + c1[1]) / 2.0)
    for pos in ((0, 0, 1), (1, 0, 1)):
        cell = _cell_vertices(_sticker_geometry(pos, (0, 0, 1))[0], (0, 0, 1))
        for i in range(2):
            vals = [p[i] for p in cell]
            assert min(vals) - 1e-9 <= mid[i] <= max(vals) + 1e-9

    # 转动群：单层转 4 次复原；已知序列的阶
    def order(moves) -> int:
        c = Cube()
        for i in range(1, 500):
            for mv in moves:
                c.rotate_layer(*mv)
            if c.is_solved():
                return i
        return -1

    R, Rp, U, Up = (0, 1, -1), (0, 1, 1), (1, 1, -1), (1, 1, 1)
    for axis in range(3):
        for index in (-1, 0, 1):
            for sign in (1, -1):
                assert order([(axis, index, sign)]) == 4
    assert order([R, U, Rp, Up]) == 6
    assert order([R, U]) == 105 and order([R, Up]) == 63
    assert order([R, U, U]) == 30 and order([R, R, U, U]) == 6

    # U / R / F 顺时针时贴纸的走向
    c = Cube(); c.rotate_layer(*U)
    assert not c.is_solved() and all(c.stickers[((-1, 1, z), (-1, 0, 0))] == 'F' for z in (-1, 0, 1))
    c = Cube(); c.rotate_layer(*R)
    assert all(c.stickers[((1, 1, z), (0, 1, 0))] == 'F' for z in (-1, 0, 1))
    c = Cube(); c.rotate_layer(2, 1, -1)
    assert all(c.stickers[((1, y, 1), (1, 0, 0))] == 'U' for y in (-1, 0, 1))

    # 合法状态校验：随机外转动都通过；各种非法组合都拒绝；角、棱同时各换一对才合法
    base = dict(Cube().stickers)
    rng = random.Random(20261231)
    assert validate_cube_state(base) is None
    for _ in range(30):
        c = Cube()
        for _ in range(rng.randrange(1, 30)):
            c.rotate_layer(rng.randrange(3), rng.choice((-1, 1)), rng.choice((-1, 1)))
        assert validate_cube_state(dict(c.stickers)) is None

    def swap_stickers(d, a, b, triples):
        for na, nb in zip(triples[a], triples[b]):
            d[(a, na)], d[(b, nb)] = d[(b, nb)], d[(a, na)]

    bad = dict(base)
    bad[((0, 1, 1), (0, 0, 1))], bad[((0, 1, 1), (0, 1, 0))] = (
        bad[((0, 1, 1), (0, 1, 0))], bad[((0, 1, 1), (0, 0, 1))])     # 翻转一个棱块
    assert validate_cube_state(bad) is not None

    bad = dict(base)
    pos, ns = (1, 1, 1), CORNER_TRIPLES[(1, 1, 1)]
    cols = [base[(pos, n)] for n in ns]
    for i, n in enumerate(ns):
        bad[(pos, n)] = cols[(i + 1) % 3]                             # 扭转一个角块
    assert validate_cube_state(bad) is not None

    bad = dict(base)
    swap_stickers(bad, (1, 1, 1), (1, 1, -1), CORNER_TRIPLES)        # 仅换两个角块
    assert validate_cube_state(bad) is not None
    swap_stickers(bad, (1, 1, 0), (-1, 1, 0), EDGE_PAIRS)            # 角、棱各换一对 → 合法
    assert validate_cube_state(bad) is None

    bad = dict(base)
    swap_stickers(bad, (1, 1, 0), (-1, 1, 0), EDGE_PAIRS)            # 仅换两个棱块
    assert validate_cube_state(bad) is not None

    bad = dict(base)
    bad[((1, 1, 1), (0, 1, 0))] = 'D'                                # 贴纸颜色重复
    assert validate_cube_state(bad) is not None

    # 整体旋转归一化：24 种朝向；含中层转动的打乱都能转正并通过校验
    assert len(CUBE_ROTATIONS) == 24 and normalize_centers(dict(base)) == base
    for _ in range(30):
        c = Cube()
        for _ in range(rng.randrange(1, 25)):
            c.rotate_layer(rng.randrange(3), rng.choice((-1, 0, 1)), rng.choice((-1, 1)))
        fixed = normalize_centers(dict(c.stickers))
        assert fixed is not None
        assert all(fixed[(n, n)] == face for face, n in FACE_NORMALS.items())
        assert validate_cube_state(fixed) is None
        assert sorted(fixed.values()) == sorted(c.stickers.values())

    # 拆装模型：零件枚举顺序与校验索引一致；打乱 → 拆成零件 → 原样装回不变
    assert len(CORNER_POSITIONS) == 8 and len(EDGE_POSITIONS) == 12 and len(ALL_SLOTS) == 20
    assert set(PIECE_FACES) == set(ALL_SLOTS)
    for i, p in enumerate(CORNER_POSITIONS):
        assert _VALID_CORNER_KEYS[frozenset(PIECE_FACES[p])] == i and len(PIECE_FACES[p]) == 3
    for i, p in enumerate(EDGE_POSITIONS):
        assert _VALID_EDGE_KEYS[frozenset(PIECE_FACES[p])] == i and len(PIECE_FACES[p]) == 2
    solved_slots = piece_slots_from_stickers(dict(base))
    assert solved_slots == {p: (p, 0) for p in ALL_SLOTS}
    for _ in range(20):
        c = Cube()
        for _ in range(rng.randrange(1, 30)):
            c.rotate_layer(rng.randrange(3), rng.choice((-1, 1)), rng.choice((-1, 1)))
        slots = piece_slots_from_stickers(dict(c.stickers))
        assert slots is not None and len(slots) == 20
        assert build_piece_stickers(slots) == dict(c.stickers)
        assert validate_cube_state(build_piece_stickers(slots)) is None

    # 任意拼装（含非法）→ 自动修正后必合法且零件不增不减；不完整/重复的输入返回 None
    rng2 = random.Random(777)
    seen_bad = 0
    for _ in range(60):
        cp, ep = list(CORNER_POSITIONS), list(EDGE_POSITIONS)
        rng2.shuffle(cp); rng2.shuffle(ep)
        slots = {p: (cp[i], rng2.randrange(3)) for i, p in enumerate(CORNER_POSITIONS)}
        slots.update({p: (ep[i], rng2.randrange(2)) for i, p in enumerate(EDGE_POSITIONS)})
        seen_bad += validate_cube_state(build_piece_stickers(slots)) is not None
        fixed = fix_piece_slots(slots)
        assert fixed is not None
        assert validate_cube_state(build_piece_stickers(fixed)) is None
        assert sorted(v[0] for v in fixed.values()) == sorted(ALL_SLOTS)
    assert seen_bad > 30
    assert fix_piece_slots(solved_slots) == solved_slots
    partial = dict(solved_slots); partial[CORNER_POSITIONS[0]] = None
    dup = dict(solved_slots); dup[CORNER_POSITIONS[0]] = dup[CORNER_POSITIONS[1]]
    assert fix_piece_slots(partial) is None and fix_piece_slots(dup) is None

    # 四元数视角：初始矩阵 == 旧 yaw/pitch 公式；任意方向连续旋转保持正交；转整圈回原位
    mat = _q_matrix(INITIAL_Q)
    cy, sy = math.cos(VIEW_YAW), math.sin(VIEW_YAW)
    cp, sp = math.cos(VIEW_PITCH), math.sin(VIEW_PITCH)
    for v in ((1.0, 2.0, 3.0), (-2.0, 0.5, 1.0), (0.3, -1.7, 2.2)):
        x, y, z = v
        x, z = x * cy + z * sy, -x * sy + z * cy
        y, z = y * cp - z * sp, y * sp + z * cp
        got = tuple(mat[r * 3] * v[0] + mat[r * 3 + 1] * v[1] + mat[r * 3 + 2] * v[2] for r in range(3))
        assert all(abs(got[i] - (x, y, z)[i]) < 1e-9 for i in range(3)), v

    rng_q = random.Random(4242)
    q = INITIAL_Q
    for _ in range(400):
        q = _q_normalize(_q_mul(
            _q_mul(_q_from_axis(AXIS_Y, rng_q.uniform(-math.pi, math.pi)),
                   _q_from_axis(AXIS_X, rng_q.uniform(-math.pi, math.pi))), q))
        m = _q_matrix(q)
        assert all(abs(sum(m[i * 3 + k] * m[j * 3 + k] for k in range(3))
                       - (1.0 if i == j else 0.0)) < 1e-9 for i in range(3) for j in range(3))
    q = INITIAL_Q
    for _ in range(360):
        q = _q_normalize(_q_mul(_q_from_axis(AXIS_X, math.radians(1.0)), q))
    assert _q_angle(q, INITIAL_Q) < 1e-6
    q_top = _q_mul(_q_from_axis(AXIS_X, math.radians(90.0)), INITIAL_Q)
    q_bot = _q_mul(_q_from_axis(AXIS_X, math.radians(-90.0)), INITIAL_Q)
    assert abs(_q_angle(q_top, q_bot) - math.pi) < 1e-6

    # 背面小窗矩阵 = 主视角绕相机竖轴转 180°；俯视正上方时渲染仍有可见贴纸且坐标有限
    mb = _q_matrix(_q_mul(_q_from_axis(AXIS_Y, math.pi), q_top))
    assert all(abs(mb[i] - Cube3D._back_matrix(_q_matrix(q_top))[i]) < 1e-9 for i in range(9))
    img, polys, _view = _render_scene(Cube().stickers, DEFAULT_PALETTE, _q_matrix(q_top), 400, 400, 1)
    assert polys and len(img.tobytes()) > 0
    assert all(math.isfinite(c) for p in polys for xy in p[0] for c in xy)

    print('自检全部通过。')


def main() -> None:
    if '--check' in sys.argv[1:]:
        self_check()
        return
    if os.name != 'nt' and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        sys.stderr.write(
            '当前环境没有图形桌面（未设置 DISPLAY / WAYLAND_DISPLAY），tkinter 窗口无法打开。\n'
            '本程序是本地桌面程序：请在带桌面的电脑上运行（Windows 可直接双击 Cube3D.exe），\n'
            '无界面的服务器 / GitHub Codespaces 只能运行  python3 cube3d.py --check  做逻辑自检。\n'
        )
        raise SystemExit(1)
    Cube3D().root.mainloop()


if __name__ == '__main__':
    main()
