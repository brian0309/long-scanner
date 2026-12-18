"""
Long Page Scanner  -  Epson L3210 (A4 flatbed) + OpenCV + PyQt6      (single file)

Scan a long sheet (8.5x13 / 8.5x14 in) in two halves and merge them:
  1. Scan the TOP half    (top of the page at the glass reference corner)
  2. Scan the BOTTOM half (slide the page down so its bottom edge reaches the other end)
  3. The app finds the overlap automatically and stitches the two scans.

Install (Windows):
    python -m pip install PyQt6 opencv-python numpy pywin32

Run:
    python long_page_scanner_app.py

Scanning uses Windows WIA. If direct scanning fails, tick "Use Windows scan dialog",
or scan with Epson Scan 2 and load the images with "Open...".
"""

import html
import json
import math
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import cv2
import numpy as np

from PyQt6.QtCore import (Qt, QObject, QPointF, QRect, QMarginsF, QSettings, QSize, QSizeF,
                          QStandardPaths, QTimer, pyqtSignal)
from PyQt6.QtGui import (QColor, QFont, QIcon, QImage, QKeySequence, QPageLayout, QPageSize,
                         QPainter, QPdfWriter, QPen, QPixmap, QPolygonF)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

def resource_path(*parts):
    """Path to a bundled resource, whether run from source or from the frozen exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


def app_icon():
    """App/window icon from assets/logo.png, or an empty QIcon if it is missing."""
    path = resource_path("assets", "logo.png")
    return QIcon(str(path)) if path.exists() else QIcon()


# Shown in the About dialog. The GitHub Actions build overwrites these by
# baking an about_info.json (from the APP_AUTHOR_NAME / APP_CONTACT_EMAIL repo
# variables + the release version) next to the exe; these are the fallbacks
# when running from source or when the variables are unset.
ABOUT_DEFAULTS = {
    "author_name": "Brian Carlo",
    "author_email": "you@example.com",
    "version": "1.0.0",
    "repo_url": "https://github.com/brian0309/long-scanner",
}


def load_about_info():
    info = dict(ABOUT_DEFAULTS)
    path = resource_path("about_info.json")
    try:
        baked = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return info
    for key in info:
        value = baked.get(key)
        if isinstance(value, str) and value.strip():
            info[key] = value.strip()
    return info


# --------------------------------------------------------------------------
# WIA (Windows scanner access)
# --------------------------------------------------------------------------
WIA_FMT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
WIA_FMT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"

# WIA property IDs
P_INTENT, P_XRES, P_YRES = 6146, 6147, 6148
P_XPOS, P_YPOS, P_XEXT, P_YEXT = 6149, 6150, 6151, 6152
P_MAX_W, P_MAX_H = 6165, 6166          # 1/1000 inch
P_DATATYPE = 4103                       # 2 = gray, 3 = color


def _wia_modules():
    import pythoncom
    import win32com.client
    return pythoncom, win32com.client


def wia_list_scanners():
    """Return [(name, device_id), ...] for connected WIA scanners."""
    _, client = _wia_modules()
    dm = client.Dispatch("WIA.DeviceManager")
    scanners, others = [], []
    for i in range(1, dm.DeviceInfos.Count + 1):
        info = dm.DeviceInfos.Item(i)
        try:
            name = info.Properties("Name").Value
        except Exception:
            name = f"WIA device {i}"
        (scanners if info.Type == 1 else others).append((name, info.DeviceID))
    # some drivers report an odd Type, so fall back to listing everything
    return scanners or others


def wia_pick_device():
    """Open the Windows 'select scanner' dialog. Returns (name, device_id) or None."""
    _, client = _wia_modules()
    dlg = client.Dispatch("WIA.CommonDialog")
    dev = dlg.ShowSelectDevice(1, True, False)   # 1 = scanner, always show list
    if dev is None:
        return None
    try:
        name = dev.Properties("Name").Value
    except Exception:
        name = "Selected scanner"
    return name, dev.DeviceID


def _set_prop(item, prop_id, value):
    for i in range(1, item.Properties.Count + 1):
        p = item.Properties.Item(i)
        if p.PropertyID == prop_id:
            try:
                p.Value = value
                return True
            except Exception:
                return False
    return False


def _get_prop(item, prop_id):
    for i in range(1, item.Properties.Count + 1):
        p = item.Properties.Item(i)
        if p.PropertyID == prop_id:
            try:
                return p.Value
            except Exception:
                return None
    return None


def _decode(binary):
    arr = np.frombuffer(bytes(binary), np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Scanner returned data OpenCV could not decode.")
    return img


def wia_scan(device_id, dpi=300, color=True, use_dialog=False, progress=None):
    """Scan the full flatbed area and return a BGR image.
    progress(text) is called with the current phase (optional)."""
    def say(msg):
        if progress:
            progress(msg)

    pythoncom, client = _wia_modules()
    pythoncom.CoInitialize()          # needed because we run in a worker thread
    try:
        say("Connecting to the scanner")
        dm = client.Dispatch("WIA.DeviceManager")
        device = None
        for i in range(1, dm.DeviceInfos.Count + 1):
            info = dm.DeviceInfos.Item(i)
            if info.DeviceID == device_id:
                device = info.Connect()
                break
        if device is None:
            raise RuntimeError("Scanner not found. Is it on and connected?")

        if use_dialog:
            say("Waiting for the Windows scan dialog")
            dlg = client.Dispatch("WIA.CommonDialog")
            img = dlg.ShowAcquireImage(1, 1 if color else 2, 0, WIA_FMT_PNG, False, True, False)
            if img is None:
                raise RuntimeError("Scan cancelled.")
            return _decode(img.FileData.BinaryData)

        say("Preparing scan settings")
        item = device.Items.Item(1)
        _set_prop(item, P_INTENT, 1 if color else 2)
        _set_prop(item, P_DATATYPE, 3 if color else 2)
        _set_prop(item, P_XRES, dpi)
        _set_prop(item, P_YRES, dpi)

        max_w = _get_prop(item, P_MAX_W) or 8500      # 8.5 in
        max_h = _get_prop(item, P_MAX_H) or 11690     # A4 length
        _set_prop(item, P_XPOS, 0)
        _set_prop(item, P_YPOS, 0)
        _set_prop(item, P_XEXT, int(max_w / 1000 * dpi))
        _set_prop(item, P_YEXT, int(max_h / 1000 * dpi))

        last = None
        say("Scanning and transferring (scanner head is moving)")
        for fmt in (WIA_FMT_PNG, WIA_FMT_BMP):
            try:
                image = item.Transfer(fmt)
                say("Decoding the image")
                return _decode(image.FileData.BinaryData)
            except Exception as e:  # try next format
                last = e
        raise RuntimeError(f"Scan failed: {last}")
    finally:
        pythoncom.CoUninitialize()


# --------------------------------------------------------------------------
# Stitching (OpenCV)
# --------------------------------------------------------------------------
def imread_unicode(path):
    data = np.fromfile(path, np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Could not read image: " + path)
    return img


def imwrite_unicode(path, img):
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError("Could not encode image")
    buf.tofile(path)


def _gray(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def find_offset(img1, img2, min_score=0.55):
    """
    Find where img2's top-left corner sits in img1's coordinates.
    Returns (dx, dy, score) or None.  dy is usually ~ (h1 - overlap).
    """
    if img1.shape[1] != img2.shape[1]:
        # same dpi should give same width; tolerate small differences
        img2 = cv2.resize(img2, (img1.shape[1], int(img2.shape[0] * img1.shape[1] / img2.shape[1])))

    g1f, g2f = _gray(img1), _gray(img2)
    s = min(1.0, 900.0 / g1f.shape[0])
    g1 = cv2.resize(g1f, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    g2 = cv2.resize(g2f, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)

    h2s, w2s = g2.shape
    m = int(0.08 * w2s)                      # horizontal margin => allows sideways shift
    bh = max(30, int(0.10 * h2s))            # band height
    results = []                             # (score, dx, dy, band_y)
    for y in range(0, max(1, int(0.75 * h2s) - bh), max(1, bh // 2)):
        tpl = g2[y:y + bh, m:w2s - m]
        if tpl.std() < 10:                   # blank band -> useless
            continue
        res = cv2.matchTemplate(g1, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        results.append((mx, loc[0] - m, loc[1] - y, y))

    results = [r for r in results if r[0] >= min_score]
    if not results:
        return None

    # vote: the true offset is the one most bands agree on
    best_cluster, best_val = None, -1
    for r in results:
        cluster = [q for q in results if abs(q[1] - r[1]) <= 3 and abs(q[2] - r[2]) <= 3]
        val = sum(q[0] for q in cluster)
        if val > best_val:
            best_val, best_cluster = val, cluster
    score = float(np.mean([q[0] for q in best_cluster]))
    rep = max(best_cluster, key=lambda q: q[0])
    dx_f, dy_f, band_y = int(round(rep[1] / s)), int(round(rep[2] / s)), int(round(rep[3] / s))

    # ---- refine at full resolution around the coarse answer
    h2, w2 = g2f.shape
    mf = int(0.08 * w2)
    bhf = min(int(bh / s), h2 - band_y)
    tpl = g2f[band_y:band_y + bhf, mf:w2 - mf]
    pad = int(6 / s) + 4
    cy0 = max(0, dy_f + band_y - pad)
    cy1 = min(g1f.shape[0], dy_f + band_y + bhf + pad)
    cx0 = max(0, dx_f + mf - pad)
    cx1 = min(g1f.shape[1], dx_f + mf + tpl.shape[1] + pad)
    crop = g1f[cy0:cy1, cx0:cx1]
    if tpl.std() > 5 and crop.shape[0] >= tpl.shape[0] and crop.shape[1] >= tpl.shape[1]:
        res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        if mx > 0.5:
            dx_f = cx0 + loc[0] - mf
            dy_f = cy0 + loc[1] - band_y
            score = float(mx)
    return dx_f, dy_f, score


def compose(img1, img2, dx, dy, feather=25):
    """Place img2 at (dx, dy) relative to img1 and blend a seam in the middle of the overlap."""
    h1, w1 = img1.shape[:2]
    h2, w2 = img2.shape[:2]
    if dy <= 0 or dy + h2 <= h1:
        raise ValueError("Offsets do not make sense (second scan must extend below the first).")

    x_min = min(0, dx)
    W = max(w1, dx + w2) - x_min
    H = dy + h2
    x1, x2 = -x_min, dx - x_min
    canvas = np.full((H, W, 3), 255, np.uint8)

    if dy >= h1:  # no overlap, just stack (leaves a white gap)
        canvas[:h1, x1:x1 + w1] = img1
        canvas[dy:dy + h2, x2:x2 + w2] = img2
        return canvas

    seam = (dy + h1) // 2
    f = max(1, min(feather, (h1 - dy) // 2))
    a, b = seam - f, seam + f
    canvas[:a, x1:x1 + w1] = img1[:a]
    canvas[b:H, x2:x2 + w2] = img2[b - dy:]

    s1 = np.full((b - a, W, 3), 255, np.uint8)
    s2 = np.full((b - a, W, 3), 255, np.uint8)
    s1[:, x1:x1 + w1] = img1[a:b]
    s2[:, x2:x2 + w2] = img2[a - dy:b - dy]
    alpha = np.linspace(0, 1, b - a, dtype=np.float32)[:, None, None]
    canvas[a:b] = (s1 * (1 - alpha) + s2 * alpha).astype(np.uint8)
    return canvas


def backup_stitch(img1, img2):
    """
    Last-resort merge with OpenCV's own cv2.Stitcher (SCANS mode, feature based).
    Returns the merged image, or None if it fails or gives an implausible result.
    """
    try:
        create = getattr(cv2, "Stitcher_create", None) or cv2.Stitcher.create
        mode = getattr(cv2, "Stitcher_SCANS", None)
        if mode is None:
            mode = cv2.Stitcher.SCANS
        status, out = create(mode).stitch([img1, img2])
    except Exception:
        return None
    if status != 0 or out is None or out.size == 0:       # 0 == Stitcher.OK
        return None
    h1, h2 = img1.shape[0], img2.shape[0]
    h, w = out.shape[:2]
    # sanity: must be taller than either scan, not taller than both stacked, not much wider
    if h < max(h1, h2) * 1.05 or h > (h1 + h2) * 1.02 or w > max(img1.shape[1], img2.shape[1]) * 1.3:
        return None
    return out


def stitch(img_top, img_bottom, manual_overlap=None):
    """
    Returns (merged_image, info_text).
    manual_overlap: overlap in pixels (skips automatic matching).
    If the normal match fails, OpenCV's cv2.Stitcher is tried automatically as a backup.
    """
    if manual_overlap is not None:
        dy = img_top.shape[0] - int(manual_overlap)
        merged = compose(img_top, img_bottom, 0, dy)
        return merged, f"Manual overlap {manual_overlap}px"

    found = find_offset(img_top, img_bottom)
    if found is None:
        merged = backup_stitch(img_top, img_bottom)
        if merged is None:
            raise RuntimeError("Could not find the overlap between the two scans, and OpenCV's "
                               "backup stitcher could not join them either.")
        return merged, ("the normal match failed, so OpenCV's backup stitcher was used - "
                        "please check the seam carefully")

    dx, dy, score = found
    if dy < 0:  # scans were done in the wrong order -> swap
        merged = compose(img_bottom, img_top, -dx, -dy)
        order = " (scans were swapped)"
        overlap = img_bottom.shape[0] + dy
    else:
        merged = compose(img_top, img_bottom, dx, dy)
        order = ""
        overlap = img_top.shape[0] - dy
    info = f"overlap {overlap}px, shift {dx}px, match {score:.2f}"
    if score < 0.7:
        info += " (low confidence - check the seam, was the page crooked?)"
    return merged, info + order


# --------------------------------------------------------------------------
# Theme
# --------------------------------------------------------------------------
DARK = dict(bg="#0e1015", surface="#171a21", surface2="#1f232c", border="#2a2f3a",
            text="#e8eaf0", muted="#8d95a5", accent="#4f8cff", accentHover="#6a9fff",
            accentSoft="#18253f", accentDisabled="#2b4373", success="#34c58a", successSoft="#14302a")
LIGHT = dict(bg="#f3f5f9", surface="#ffffff", surface2="#eef1f6", border="#dde2ea",
             text="#1b1f27", muted="#697284", accent="#2f6df6", accentHover="#4a82fb",
             accentSoft="#e7eeff", accentDisabled="#a9c2f8", success="#1f9d6a", successSoft="#e2f6ed")

QSS = """
QWidget { color:@text; font-size:13px; }
QMainWindow, QWidget#root { background:@bg; }
QLabel { background:transparent; }
QFrame#card { background:@surface; border:1px solid @border; border-radius:14px; }
QLabel#title { font-size:19px; font-weight:700; }
QLabel#muted { color:@muted; }
QLabel#section { color:@muted; font-size:11px; font-weight:700; letter-spacing:1px; }
QLabel#cardTitle { font-size:14px; font-weight:600; }
QLabel#badge { background:@surface2; color:@muted; border-radius:8px; padding:2px 9px; font-size:11px; }
QLabel#preview { background:@surface2; border:1px dashed @border; border-radius:10px; color:@muted; }
QLabel#preview[filled="true"] { border:1px solid @border; }
QFrame#tip { background:@accentSoft; border:1px solid @accent; border-radius:12px; }
QLabel#step { padding:6px 16px; border-radius:16px; background:@surface; border:1px solid @border;
              color:@muted; font-weight:600; }
QLabel#step[state="active"] { background:@accent; border-color:@accent; color:white; }
QLabel#step[state="done"] { background:@successSoft; border-color:@success; color:@success; }
QPushButton { border-radius:9px; padding:8px 14px; font-weight:600; border:1px solid @border;
              background:@surface2; }
QPushButton:hover { border-color:@accent; }
QPushButton:disabled { color:@muted; background:@surface; border-color:@border; }
QPushButton[kind="primary"] { background:@accent; border-color:@accent; color:white; }
QPushButton[kind="primary"]:hover { background:@accentHover; border-color:@accentHover; }
QPushButton[kind="primary"]:disabled { background:@accentDisabled; border-color:@accentDisabled; color:#d8e2f8; }
QPushButton[kind="ghost"] { background:transparent; border-color:transparent; color:@muted; }
QPushButton[kind="ghost"]:hover { color:@text; background:@surface2; }
QComboBox, QSpinBox { background:@surface2; border:1px solid @border; border-radius:8px;
                      padding:6px 10px; min-height:20px; }
QComboBox:hover, QSpinBox:hover { border-color:@accent; }
QComboBox::drop-down { border:none; width:28px; }
QComboBox::down-arrow { image:url("@arrowIcon"); width:12px; height:12px; }
QSpinBox::up-button, QSpinBox::down-button { width:0; border:none; }
QComboBox QAbstractItemView { background:@surface; border:1px solid @border; outline:0;
                              selection-background-color:@accent; selection-color:white; }
QSpinBox:disabled { color:@muted; }
QCheckBox { spacing:9px; }
QCheckBox::indicator { width:18px; height:18px; border-radius:5px; border:1px solid @border;
                       background:@surface2; }
QCheckBox::indicator:checked { background:@accent; border-color:@accent; image:url("@checkIcon"); }
QGraphicsView { background:@surface2; border:1px solid @border; border-radius:10px; }
QProgressBar { background:@surface2; border:none; border-radius:4px; min-height:8px; max-height:8px; }
QProgressBar::chunk { background:@accent; border-radius:4px; }
"""


def make_icons(name, muted):
    """Draw the small arrow / check icons the stylesheet needs and return their paths."""
    folder = Path(tempfile.gettempdir()) / "long_page_scanner_icons"
    folder.mkdir(exist_ok=True)

    def draw(file, size, color, points, width):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        p.end()
        pm.save(str(file))
        return file.as_posix()

    return {
        "arrowIcon": draw(folder / f"arrow_{name}.png", 24, muted, [(6, 9), (12, 15), (18, 9)], 2.4),
        "checkIcon": draw(folder / "check.png", 18, "#ffffff", [(4.5, 9.5), (7.6, 12.8), (13.5, 5.5)], 2.4),
    }


def build_qss(theme):
    qss = QSS
    for key in sorted(theme, key=len, reverse=True):   # longest first (@accentHover before @accent)
        qss = qss.replace("@" + key, theme[key])
    return qss


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def bgr_to_qimage(img):
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    return QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()


def save_pdf(path, bgr, dpi):
    img = bgr_to_qimage(bgr)
    writer = QPdfWriter(path)
    writer.setResolution(dpi)
    writer.setPageSize(QPageSize(QSizeF(img.width() / dpi * 25.4, img.height() / dpi * 25.4),
                                 QPageSize.Unit.Millimeter))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    painter = QPainter(writer)
    painter.drawImage(QRect(0, 0, img.width(), img.height()), img)
    painter.end()


def default_save_path(filename="merged.png"):
    """Suggested save location: the user's Downloads folder (falls back to the home folder)."""
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    if not folder or not os.path.isdir(folder):
        folder = str(Path.home())
    return os.path.join(folder, filename)


def set_prop(widget, name, value):
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def button(text, kind="secondary"):
    b = QPushButton(text)
    b.setProperty("kind", kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def label(text, name=None, wrap=False):
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Card(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("card")


class Preview(QLabel):
    """Image area that always shows the picture fitted inside, and accepts dropped files."""
    fileDropped = pyqtSignal(str)
    clicked = pyqtSignal()

    def __init__(self, placeholder, accept_drop=False):
        super().__init__(placeholder)
        self.setObjectName("preview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(140, 160)
        self.setWordWrap(True)
        self._placeholder = placeholder
        self._pix = None
        self.setAcceptDrops(accept_drop)

    def set_image(self, bgr):
        h = bgr.shape[0]
        if h > 1400:                       # keep the preview light
            sc = 1400.0 / h
            bgr = cv2.resize(bgr, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        self._pix = QPixmap.fromImage(bgr_to_qimage(bgr))
        set_prop(self, "filled", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to open a zoomable preview")
        self._refit()

    def clear_image(self):
        self._pix = None
        set_prop(self, "filled", False)
        self.unsetCursor()
        self.setToolTip("")
        self._refit()

    def _refit(self):
        if self._pix is None:
            self.setPixmap(QPixmap())
            self.setText(self._placeholder)
            return
        self.setText("")
        self.setPixmap(self._pix.scaled(self.size() - QSize(16, 16),
                                        Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refit()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if (self._pix is not None and e.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(e.position().toPoint())):
            self.clicked.emit()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.fileDropped.emit(urls[0].toLocalFile())


class ZoomView(QGraphicsView):
    """Image view: wheel = zoom (under the cursor), drag = pan, double-click = fit / 100%."""
    zoomChanged = pyqtSignal(float)
    MAX_ZOOM = 8.0

    def __init__(self, pixmap):
        super().__init__()
        self._scene = QGraphicsScene(self)
        self._item = self._scene.addPixmap(pixmap)
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._fit = True

    # -- helpers
    def zoom(self):
        return self.transform().m11()

    def _fit_scale(self):
        vp, pm = self.viewport().size(), self._item.pixmap()
        return min(vp.width() / pm.width(), vp.height() / pm.height())

    def _apply(self, z):
        z = max(min(self._fit_scale(), 0.05), min(z, self.MAX_ZOOM))
        cur = self.zoom()
        if cur > 0:
            self.scale(z / cur, z / cur)
        self.zoomChanged.emit(self.zoom())

    # -- public actions
    def fit(self):
        self._fit = True
        self.resetTransform()
        self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)
        self.zoomChanged.emit(self.zoom())

    def zoom_by(self, factor):
        self._fit = False
        self._apply(self.zoom() * factor)

    def actual_size(self):
        self._fit = False
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._apply(1.0)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def toggle(self):
        if self._fit or abs(self.zoom() - 1.0) > 0.01:
            self.actual_size()
        else:
            self.fit()

    # -- events
    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy:
            self.zoom_by(1.2 ** (dy / 120.0))
        e.accept()

    def mouseDoubleClickEvent(self, e):
        self.toggle()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()

    def showEvent(self, e):
        super().showEvent(e)
        if self._fit:
            self.fit()


class ZoomDialog(QDialog):
    def __init__(self, bgr, title, parent=None):
        super().__init__(parent)
        self.setObjectName("root")                 # picks up the app theme
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"{title}  -  {bgr.shape[1]} x {bgr.shape[0]} px")
        self.resize(1000, 820)

        self.view = ZoomView(QPixmap.fromImage(bgr_to_qimage(bgr)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        out_b, in_b = button("\u2212"), button("+")
        fit_b, one_b = button("Fit"), button("100%")
        out_b.clicked.connect(lambda: self.view.zoom_by(1 / 1.25))
        in_b.clicked.connect(lambda: self.view.zoom_by(1.25))
        fit_b.clicked.connect(self.view.fit)
        one_b.clicked.connect(self.view.actual_size)
        self.zoom_label = label("", "badge")
        hint = label("Scroll to zoom   -   drag to pan   -   double-click: fit / 100%", "muted")
        for w in (out_b, in_b, fit_b, one_b, self.zoom_label):
            bar.addWidget(w)
        bar.addSpacing(12)
        bar.addWidget(hint)
        bar.addStretch(1)
        close_b = button("Close", "ghost")
        close_b.clicked.connect(self.close)
        bar.addWidget(close_b)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)

        self.view.zoomChanged.connect(lambda z: self.zoom_label.setText(f"{z * 100:.0f}%"))

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.view.zoom_by(1.25)
        elif k == Qt.Key.Key_Minus:
            self.view.zoom_by(1 / 1.25)
        elif k == Qt.Key.Key_0:
            self.view.fit()
        elif k == Qt.Key.Key_1:
            self.view.actual_size()
        else:
            super().keyPressEvent(e)


class Bridge(QObject):
    finished = pyqtSignal(str, object, object)   # task, result, error
    phase = pyqtSignal(str)                      # live scan phase text


class AboutDialog(QDialog):
    """About / credits dialog. Name, email and version come from load_about_info()."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("root")                 # picks up the app theme
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("About Long Page Scanner")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(440)
        info = load_about_info()
        name = html.escape(info["author_name"])
        email = html.escape(info["author_email"])
        repo = html.escape(info["repo_url"], quote=True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(8)

        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(str(resource_path("assets", "logo.png")))
        if not pix.isNull():
            logo.setPixmap(pix.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(logo)

        title = label("Long Page Scanner", "title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)
        ver = label(f"Version {html.escape(info['version'])}", "muted")
        ver.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ver)

        desc = label("Scan a long sheet in two halves on an A4 flatbed scanner "
                     "(Folio 8.5 x 13 in / Legal 8.5 x 14 in) and stitch it into "
                     "one page automatically.", wrap=True)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(desc)
        lay.addSpacing(6)

        credits_head = label("CREDITS", "section")
        credits_head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(credits_head)
        accent = "#4f8cff" if getattr(parent, "dark", True) else "#2f6df6"
        credits = QLabel(f"Created by <b>{name}</b><br>"
                         f'<a href="mailto:{email}" style="color:{accent}">{email}</a><br>'
                         f'<a href="{repo}" style="color:{accent}">github.com/brian0309/long-scanner</a>')
        credits.setOpenExternalLinks(True)
        credits.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(credits)

        tech = label("Built with PyQt6, OpenCV and NumPy. "
                     "Packaged with PyInstaller and Inno Setup.", "muted", wrap=True)
        tech.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(tech)
        lay.addSpacing(8)

        row = QHBoxLayout()
        row.addStretch(1)
        close_btn = button("Close", "primary")
        close_btn.clicked.connect(self.close)
        row.addWidget(close_btn)
        row.addStretch(1)
        lay.addLayout(row)


class HelpImageLabel(QLabel):
    """Help picture that emits clicked() when clicked (only if it has a pixmap)."""
    clicked = pyqtSignal()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        pix = self.pixmap()
        if (pix is not None and not pix.isNull() and e.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(e.position().toPoint())):
            self.clicked.emit()


class HelpDialog(QDialog):
    """Help dialog: the two placement pictures (assets/help1.png, help2.png),
    with a short guide to using the app below them. Images scale to the
    dialog width and the content scrolls on small screens. Clicking a picture
    opens it in the shared ZoomDialog (scroll-zoom in/out, drag to pan,
    Fit / 100%, double-click toggles)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("root")                 # picks up the app theme
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Help - Long Page Scanner")
        self.setWindowIcon(app_icon())
        self.resize(760, 720)
        self.setMinimumSize(640, 480)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label("How to scan a long page", "title"))
        lay.addWidget(label("Click a picture to zoom in on it.", "muted"))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setObjectName("root")   # theme background, not default grey
        content = QWidget()
        content.setObjectName("root")                 # picks up the app theme
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 8, 0)
        body.setSpacing(12)

        self._images = []                          # (label, original pixmap)
        for filename, title in (("help1.png", "First scan"), ("help2.png", "Second scan")):
            img = HelpImageLabel()
            img.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pix = QPixmap(str(resource_path("assets", filename)))
            if pix.isNull():
                img.setText(f"{filename} could not be loaded.")
                img.setObjectName("muted")
            else:
                self._images.append((img, pix))
                img.setCursor(Qt.CursorShape.PointingHandCursor)
                img.setToolTip("Click to zoom in")
                img.clicked.connect(lambda f=filename, t=title: self._open_zoom(f, t))
            body.addWidget(img)

        body.addWidget(label("USING THE APP", "section"))
        steps = label(
            "<b>1.</b>  Choose your scanner (<b>Refresh</b> or <b>Pick...</b>), then set the "
            "resolution and colour mode - 300 dpi, Colour is a good default.<br>"
            "<b>2.</b>  Scan the <b>top half</b> as in the first picture - press <b>Scan</b> on the "
            "Top half card. You can also use <b>Open...</b> or drag and drop an existing scan "
            "onto the card.<br>"
            "<b>3.</b>  Slide the page and scan the <b>bottom half</b> as in the second picture. "
            "The app merges the halves automatically (or press <b>Merge</b>).<br>"
            "<b>4.</b>  Click any preview to zoom in and check the seam, then press "
            "<b>Save...</b> to save the merged page as PNG, JPEG or PDF.<br><br>"
            "Keep the page straight and its left edge in the same place for both scans. "
            "If direct scanning fails, tick <b>Use Windows scan dialog</b>, or scan with "
            "Epson Scan 2 and load the images with <b>Open...</b> If the seam is off, "
            "try <b>Manual overlap</b> in the sidebar.", wrap=True)
        body.addWidget(steps)
        body.addStretch(1)

        self.scroll.setWidget(content)
        lay.addWidget(self.scroll, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        close_btn = button("Close", "primary")
        close_btn.clicked.connect(self.close)
        row.addWidget(close_btn)
        lay.addLayout(row)

    def _refit_images(self):
        width = self.scroll.viewport().width() - 16
        if width <= 0:
            return
        for img, pix in self._images:
            w = min(width, pix.width())
            img.setPixmap(pix.scaled(w, int(w * pix.height() / pix.width()),
                                     Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))

    def _open_zoom(self, filename, title):
        """Open a help picture in the shared ZoomDialog (zoom in/out, pan, Fit/100%)."""
        try:
            bgr = imread_unicode(str(resource_path("assets", filename)))
        except Exception as e:
            QMessageBox.warning(self, "Help image", str(e))
            return
        ZoomDialog(bgr, title, self).show()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refit_images()


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
# rough first-time guess (seconds) until the app has learned your scanner's real speed
DEFAULT_SCAN_SECS = {150: 10, 200: 14, 300: 22, 600: 60}

PAPERS = {"Folio  8.5 x 13 in": 13.0, "Legal  8.5 x 14 in": 14.0, "Not sure": None}

TIPS = [
    "Step 1 - Put the page face down with the TOP at the glass reference corner (arrow mark). "
    "The bottom will hang out. Then press  Scan  on the Top half card.",
    "Step 2 - Slide the page along the glass so its BOTTOM edge reaches the end of the glass, opposite the arrow mark. Keep the left edge in the same place. The top will hang out. Then press  Scan  on the Bottom half card.",
    "Step 3 - Both halves are ready. Merge them, then save the result.",
    "Done - check the merged preview, then press  Save .",
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Long Page Scanner")
        self.setWindowIcon(app_icon())
        self.resize(1220, 780)
        self.setMinimumSize(1000, 660)

        self.top = self.bottom = self.merged = None
        self.devices = {}
        self.dark = True
        self.bridge = Bridge()
        self.bridge.finished.connect(self.on_task_done)
        self.bridge.phase.connect(self._on_phase)
        self.settings = QSettings("LongPageScanner", "L3210")
        self.scan_info = None
        self.tick = QTimer(self)
        self.tick.setInterval(200)
        self.tick.timeout.connect(self._tick)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(14)
        outer.addWidget(self._build_sidebar())
        outer.addLayout(self._build_main(), 1)

        self.apply_theme()
        self.update_steps()
        self.refresh_scanners()

    # ------------------------------------------------------------ UI build
    def _build_sidebar(self):
        card = Card()
        card.setFixedWidth(292)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Long Page Scanner", "title"))
        titles.addWidget(label("Epson L3210  -  A4 flatbed", "muted"))
        head.addLayout(titles, 1)
        logo = QLabel()
        logo.setFixedSize(44, 44)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(str(resource_path("assets", "logo.png")))
        if not pix.isNull():
            logo.setPixmap(pix.scaled(44, 44, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        head.addWidget(logo)
        lay.addLayout(head)
        lay.addSpacing(10)

        lay.addWidget(label("SCANNER", "section"))
        self.dev_box = QComboBox()
        lay.addWidget(self.dev_box)
        row = QHBoxLayout()
        b1 = button("Refresh")
        b1.clicked.connect(self.refresh_scanners)
        b2 = button("Pick...")
        b2.setToolTip("Choose the scanner with the Windows dialog")
        b2.clicked.connect(self.pick_scanner)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addLayout(row)
        lay.addSpacing(10)

        lay.addWidget(label("SETTINGS", "section"))
        self.dpi_box = QComboBox()
        self.dpi_box.addItems(["150", "200", "300", "600"])
        self.dpi_box.setCurrentText("300")
        self.mode_box = QComboBox()
        self.mode_box.addItems(["Color", "Grayscale"])
        self.paper_box = QComboBox()
        self.paper_box.addItems(list(PAPERS))
        for text, w in (("Resolution (DPI)", self.dpi_box), ("Color mode", self.mode_box), ("Paper", self.paper_box)):
            lay.addWidget(label(text, "muted"))
            lay.addWidget(w)
        lay.addSpacing(10)

        lay.addWidget(label("OPTIONS", "section"))
        self.use_dialog = QCheckBox("Use Windows scan dialog")
        self.use_dialog.setToolTip("Enable this if direct scanning fails")
        self.manual = QCheckBox("Manual overlap (px)")
        self.overlap = QSpinBox()
        self.overlap.setRange(0, 12000)
        self.overlap.setSingleStep(10)
        self.overlap.setValue(2800)
        self.overlap.setEnabled(False)
        self.manual.toggled.connect(self.overlap.setEnabled)
        lay.addWidget(self.use_dialog)
        lay.addWidget(self.manual)
        lay.addWidget(self.overlap)

        lay.addStretch(1)
        self.help_btn = button("Help", "ghost")
        self.help_btn.setToolTip("How to scan a long page")
        self.help_btn.setShortcut(QKeySequence("F1"))
        self.help_btn.clicked.connect(lambda: HelpDialog(self).show())
        lay.addWidget(self.help_btn)
        self.about_btn = button("About", "ghost")
        self.about_btn.clicked.connect(lambda: AboutDialog(self).show())
        lay.addWidget(self.about_btn)
        self.theme_btn = button("Light theme", "ghost")
        self.theme_btn.clicked.connect(self.toggle_theme)
        lay.addWidget(self.theme_btn)
        return card

    def _build_main(self):
        col = QVBoxLayout()
        col.setSpacing(12)

        # stepper
        steps = QHBoxLayout()
        steps.setSpacing(8)
        self.step_labels = []
        for text in ("1  Scan top", "2  Scan bottom", "3  Merge & save"):
            s = label(text, "step")
            set_prop(s, "state", "todo")
            self.step_labels.append(s)
            steps.addWidget(s)
        steps.addStretch(1)
        col.addLayout(steps)

        # tip banner
        tip = QFrame()
        tip.setObjectName("tip")
        tl = QHBoxLayout(tip)
        tl.setContentsMargins(16, 12, 16, 12)
        self.tip_text = label("", wrap=True)
        tl.addWidget(self.tip_text)
        col.addWidget(tip)

        # previews
        content = QHBoxLayout()
        content.setSpacing(12)
        content.addWidget(self._half_card("top", "Top half"), 3)
        content.addWidget(self._half_card("bottom", "Bottom half"), 3)

        mc = Card()
        ml = QVBoxLayout(mc)
        ml.setContentsMargins(14, 14, 14, 14)
        head = QHBoxLayout()
        head.addWidget(label("Merged result", "cardTitle"))
        head.addStretch(1)
        self.merged_badge = label("", "badge")
        self.merged_badge.hide()
        head.addWidget(self.merged_badge)
        ml.addLayout(head)
        self.merged_prev = Preview("The merged page will appear here")
        self.merged_prev.clicked.connect(lambda: self.open_viewer("merged"))
        ml.addWidget(self.merged_prev, 1)
        content.addWidget(mc, 4)
        col.addLayout(content, 1)

        # bottom bar
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.status = label("Ready.", "muted", wrap=True)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(130)
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.reset_btn = button("Reset", "ghost")
        self.merge_btn = button("Merge")
        self.save_btn = button("Save...", "primary")
        self.reset_btn.clicked.connect(self.reset)
        self.merge_btn.clicked.connect(self.merge)
        self.save_btn.clicked.connect(self.save)
        bar.addWidget(self.status, 1)
        bar.addWidget(self.progress)
        bar.addWidget(self.reset_btn)
        bar.addWidget(self.merge_btn)
        bar.addWidget(self.save_btn)
        col.addLayout(bar)

        self.action_buttons = [self.merge_btn, self.save_btn, self.reset_btn,
                               self.top_scan, self.top_open, self.bottom_scan, self.bottom_open]
        return col

    def _half_card(self, which, title):
        card = Card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(title, "cardTitle"))
        head.addStretch(1)
        badge = label("", "badge")
        badge.hide()
        head.addWidget(badge)
        lay.addLayout(head)

        prev = Preview("Drop an image here\nor press Scan", accept_drop=True)
        prev.fileDropped.connect(lambda p, w=which: self.open_file(w, p))
        prev.clicked.connect(lambda w=which: self.open_viewer(w))
        lay.addWidget(prev, 1)

        row = QHBoxLayout()
        scan = button("Scan", "primary")
        scan.clicked.connect(lambda _=False, w=which: self.scan(w))
        opn = button("Open...")
        opn.clicked.connect(lambda _=False, w=which: self.open_file(w))
        row.addWidget(scan, 1)
        row.addWidget(opn)
        lay.addLayout(row)

        setattr(self, f"{which}_prev", prev)
        setattr(self, f"{which}_badge", badge)
        setattr(self, f"{which}_scan", scan)
        setattr(self, f"{which}_open", opn)
        return card

    # ------------------------------------------------------------ theme / steps
    def apply_theme(self):
        theme = dict(DARK if self.dark else LIGHT)
        theme.update(make_icons("dark" if self.dark else "light", theme["muted"]))
        QApplication.instance().setStyleSheet(build_qss(theme))
        self.theme_btn.setText("Light theme" if self.dark else "Dark theme")

    def toggle_theme(self):
        self.dark = not self.dark
        self.apply_theme()
        self.update_steps()

    def update_steps(self):
        if self.top is None:
            cur = 0
        elif self.bottom is None:
            cur = 1
        elif self.merged is None:
            cur = 2
        else:
            cur = 3
        for i, s in enumerate(self.step_labels):
            set_prop(s, "state", "done" if i < cur else ("active" if i == cur else "todo"))
        self.tip_text.setText(TIPS[cur])

    def say(self, text):
        self.status.setText(text)

    def set_busy(self, busy, msg=None, scanning=False):
        self.progress.setVisible(busy)
        if busy and scanning:
            self.progress.setRange(0, 100)     # estimated progress
            self.progress.setValue(0)
        else:
            self.progress.setRange(0, 0)       # unknown length (animated)
        for b in self.action_buttons:
            b.setEnabled(not busy)
        if msg:
            self.say(msg)

    # ------------------------------------------------------------ scanner
    def refresh_scanners(self):
        try:
            found = wia_list_scanners()
        except ImportError:
            self.devices = {}
            self.dev_box.clear()
            self.say("pywin32 is missing for this Python (" + sys.executable +
                     "). Run:  python -m pip install pywin32   - or use Open... to load images.")
            return
        except Exception as e:
            self.devices = {}
            self.dev_box.clear()
            self.say("WIA error: " + repr(e)[:160] + "  - try Pick..., or use Open...")
            return
        self.devices = dict(found)
        self.dev_box.clear()
        self.dev_box.addItems(list(self.devices))
        if self.devices:
            self.say(f"Found {len(self.devices)} device(s).")
        else:
            self.say("No scanner found. Install the full Epson L3210 driver + Epson Scan 2, "
                     "connect USB, turn the printer on, then Refresh.")

    def pick_scanner(self):
        try:
            res = wia_pick_device()
        except Exception as e:
            self.say("Windows dialog failed: " + repr(e)[:160])
            return
        if res is None:
            self.say("No scanner chosen.")
            return
        name, dev_id = res
        self.devices[name] = dev_id
        if self.dev_box.findText(name) < 0:
            self.dev_box.addItem(name)
        self.dev_box.setCurrentText(name)
        self.say("Selected: " + name)

    def scan(self, which):
        name = self.dev_box.currentText()
        if name not in self.devices:
            QMessageBox.warning(self, "Scanner", "No scanner selected.\nClick Refresh or Pick..., "
                                "or use Open... to load an image.")
            return
        dev_id = self.devices[name]
        dpi = int(self.dpi_box.currentText())
        color = self.mode_box.currentText() == "Color"
        use_dialog = self.use_dialog.isChecked()
        key = f"scan_secs/{dpi}_{'c' if color else 'g'}"
        expected = float(self.settings.value(key, DEFAULT_SCAN_SECS.get(dpi, 30)))
        self.scan_info = dict(which=which, key=key, expected=expected,
                              t0=time.monotonic(), phase="Starting")
        self.set_busy(True, f"Scanning {which} half at {dpi} dpi...", scanning=True)
        self.tick.start()

        def work():
            try:
                img = wia_scan(dev_id, dpi, color, use_dialog,
                                    progress=lambda m: self.bridge.phase.emit(m))
                self.bridge.finished.emit("scan-" + which, img, None)
            except Exception as e:
                traceback.print_exc()
                self.bridge.finished.emit("scan-" + which, None, e)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ live scan status
    def _on_phase(self, text):
        if self.scan_info:
            self.scan_info["phase"] = text

    def _tick(self):
        info = self.scan_info
        if not info:
            return
        el = time.monotonic() - info["t0"]
        ex = info["expected"]
        pct = el / ex * 90 if el < ex else 90 + 5 * (1 - math.exp(-(el - ex) / ex))
        self.progress.setValue(int(pct))
        text = f"{info['phase']}  -  {el:.0f}s elapsed, about {int(pct)}% (estimate)"
        if el > ex * 1.8:
            text += "  -  taking longer than usual, check the scanner"
        self.say(text)
        badge = getattr(self, f"{info['which']}_badge")
        badge.setText(f"Scanning... {el:.0f}s")
        badge.show()

    def _restore_badge(self, which):
        img = self.top if which == "top" else self.bottom
        badge = getattr(self, f"{which}_badge")
        if img is None:
            badge.hide()
        else:
            badge.setText(f"{img.shape[1]} x {img.shape[0]} px")

    def open_viewer(self, which):
        img = {"top": self.top, "bottom": self.bottom, "merged": self.merged}[which]
        if img is None:
            return
        title = {"top": "Top half", "bottom": "Bottom half", "merged": "Merged result"}[which]
        ZoomDialog(img, title, self).show()

    def open_file(self, which, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open image", "",
                                                  "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if not path:
            return
        try:
            self.set_half(which, imread_unicode(path))
        except Exception as e:
            QMessageBox.critical(self, "Open", str(e))

    def set_half(self, which, img):
        prev, badge = getattr(self, f"{which}_prev"), getattr(self, f"{which}_badge")
        prev.set_image(img)
        badge.setText(f"{img.shape[1]} x {img.shape[0]} px")
        badge.show()
        if which == "top":
            self.top = img
        else:
            self.bottom = img
        self.merged = None
        self.say(f"{which.capitalize()} half loaded.")
        self.update_steps()
        if self.top is not None and self.bottom is not None:
            self.merge()

    # ------------------------------------------------------------ merge / save
    def merge(self):
        if self.top is None or self.bottom is None:
            QMessageBox.information(self, "Merge", "Scan (or open) both halves first.")
            return
        manual = self.overlap.value() if self.manual.isChecked() else None
        top, bottom = self.top, self.bottom
        self.set_busy(True, "Finding the overlap and merging...")

        def work():
            try:
                self.bridge.finished.emit("merge", stitch(top, bottom, manual), None)
            except Exception as e:
                self.bridge.finished.emit("merge", None, e)

        threading.Thread(target=work, daemon=True).start()

    def on_task_done(self, task, result, err):
        self.set_busy(False)
        if task.startswith("scan-"):
            self.tick.stop()
            info, self.scan_info = self.scan_info, None
            self._restore_badge(task[5:])
            if err is None and info:          # learn this scanner's real speed
                took = time.monotonic() - info["t0"]
                self.settings.setValue(info["key"], 0.5 * info["expected"] + 0.5 * took)
            if err is not None:
                self.say("Scan failed: " + str(err))
                QMessageBox.critical(self, "Scan failed",
                                     f"{err}\n\nTip: tick 'Use Windows scan dialog', or scan with "
                                     "Epson Scan 2 and use Open...")
                return
            self.set_half(task[5:], result)
        elif task == "merge":
            if err is not None:
                self.say("Merge failed: " + str(err))
                QMessageBox.critical(self, "Merge failed",
                                     f"{err}\n\nTry 'Manual overlap' and enter the overlap in pixels "
                                     "(about 3120 for folio / 2820 for legal at 300 dpi).")
                return
            merged, info = result
            self.merged = merged
            self.merged_prev.set_image(merged)
            dpi = int(self.dpi_box.currentText())
            h, w = merged.shape[:2]
            self.merged_badge.setText(f"{w / dpi:.2f} x {h / dpi:.2f} in")
            self.merged_badge.show()
            msg = f"Merged {w} x {h} px  -  {info}."
            want = PAPERS.get(self.paper_box.currentText())
            if want and abs(h / dpi - want) > 0.4:
                msg += f"  Note: expected about {want:.0f} in tall - please check the result."
            self.say(msg)
            self.update_steps()

    def save(self):
        if self.merged is None:
            QMessageBox.information(self, "Save", "Nothing merged yet.")
            return
        path, flt = QFileDialog.getSaveFileName(self, "Save merged image", default_save_path(),
                                                "PNG (*.png);;JPEG (*.jpg);;PDF (*.pdf)")
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".pdf" if "pdf" in flt.lower() else (".jpg" if "jpeg" in flt.lower() else ".png")
        try:
            if path.lower().endswith(".pdf"):
                save_pdf(path, self.merged, int(self.dpi_box.currentText()))
            else:
                imwrite_unicode(path, self.merged)
            self.say("Saved: " + path)
        except Exception as e:
            QMessageBox.critical(self, "Save", str(e))

    def reset(self):
        self.top = self.bottom = self.merged = None
        for prev in (self.top_prev, self.bottom_prev, self.merged_prev):
            prev.clear_image()
        for badge in (self.top_badge, self.bottom_badge, self.merged_badge):
            badge.hide()
        self.update_steps()
        self.say("Ready.")


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Long Page Scanner")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
