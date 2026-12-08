# -*- coding: utf-8 -*-
"""真实渲染验证：纯文本标签必须真的画出像素（无头 QImage）"""
import importlib
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from qgis.core import QgsApplication
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtCore import QPointF
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter

REPO = (os.environ.get('PB_REPO')
        or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PKG = os.environ.get('PB_PKG', os.path.basename(REPO))
sys.path.insert(0, os.path.dirname(REPO))
label_mod = importlib.import_module(PKG + '.label_item')

app = QgsApplication([], True)
app.initQgis()
canvas = QgsMapCanvas()
canvas.resize(400, 300)

results = []


def check(name, ok, detail=''):
    results.append((name, ok, detail))
    print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail))


def render(label, w=220, h=90):
    """把标签画到透明 QImage，返回非透明像素数"""
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(0)
    painter = QPainter(img)
    painter.translate(w / 2.0, h / 2.0)
    try:
        label.paint(painter)
    finally:
        painter.end()
    count = 0
    for y in range(h):
        for x in range(w):
            if (img.pixel(x, y) >> 24) & 0xFF > 0:
                count += 1
    return count


# 气泡模式（对照）
bubble = label_mod.MeasureLabelItem(canvas)
bubble.set_label(QPointF(0, 0), ['492.5 米'])
bubble_px = render(bubble)
check('气泡标签能画出像素', bubble_px > 200, '%d px' % bubble_px)

# 纯文本模式
plain = label_mod.MeasureLabelItem(canvas)
font = QFont('Microsoft YaHei', 8)
font.setBold(True)
plain.set_plain_text(True, font=font)
plain.set_label(QPointF(0, 0), ['492.5 米'])
plain_px = render(plain)
check('纯文本标签能画出像素', plain_px > 50, '%d px' % plain_px)
check('纯文本比气泡占更少像素', plain_px < bubble_px,
      '%d < %d' % (plain_px, bubble_px))

# 纯文本没有不透明背景块（气泡有不透明底）
img = QImage(220, 90, QImage.Format.Format_ARGB32)
img.fill(0)
p = QPainter(img)
p.translate(110, 45)
plain.paint(p)
p.end()
# 四角应为全透明（气泡的圆角矩形会覆盖到边缘区域）
corners = [(2, 2), (217, 2), (2, 87), (217, 87)]
corner_alpha = [((img.pixel(x, y) >> 24) & 0xFF) for x, y in corners]
check('纯文本无背景块（四角透明）', all(a == 0 for a in corner_alpha),
      'alpha=%s' % corner_alpha)

# 多行纯文本
plain2 = label_mod.MeasureLabelItem(canvas)
plain2.set_plain_text(True, font=font)
plain2.set_label(QPointF(0, 0), ['111.1 米', '222.2 米'])
check('多行纯文本能画出像素', render(plain2) > 100, '%d px' % render(plain2))

# 清除后不画
plain.clear()
check('清除后不画任何像素', render(plain) == 0)

print()
failed = [r for r in results if not r[1]]
print('=== 汇总: %d/%d PASS' % (len(results) - len(failed), len(results)))
for name, ok, detail in failed:
    print('  FAILED:', name, detail)
app.exitQgis()
sys.exit(1 if failed else 0)