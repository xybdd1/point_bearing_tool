# -*- coding: utf-8 -*-
"""验收测试：多点线段测量（无头 QGIS）

用法（QGIS 自带的 Python）：
    "D:\\Program Files\\QGIS 4.2.0\\bin\\python-qgis.bat" dev_tests\\acceptance_line_tool.py

可选环境变量：
    PB_REPO                  被测插件目录（默认=本仓库根目录）
    PB_PKG                   包名（默认=目录名）

覆盖：
   A. 计算层：分段距离与两点测距一致 / 分段求和 / 重合点 / 转折角方向
   B. 闭合成环：周长 = 分段和 + 闭合段；面积与独立鞋带公式一致；退化情形
   C. 汇总文本：不出现方位角（标签只显示距离）
   D. 设置：标签模式默认值 / 合法值 / 非法值回退
   E. 设置对话框：标签模式下拉可读写
   F. 工具端到端（无头画布）：模拟点击加点 / 标签数量 / C 键闭合 / 重合忽略 /
      Delete 撤销 / reset_all / 结束信号
   F2. 双击左键自动闭合：闭合成环算面积 / 不残留误加节点 / 落在末点不误删 /
      少于 3 点不闭合
   G. 注册：plugin.py 已接入 LineMeasureTool
"""
import importlib
import math
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsPointXY, QgsProject,
                       QgsRectangle)
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtCore import QEvent, QPointF, Qt
from qgis.PyQt.QtGui import QKeyEvent, QMouseEvent

REPO = (os.environ.get('PB_REPO')
        or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PKG = os.environ.get('PB_PKG', os.path.basename(REPO))
sys.path.insert(0, os.path.dirname(REPO))

geodesy = importlib.import_module(PKG + '.geodesy')
line_tool = importlib.import_module(PKG + '.line_tool')
settings_mod = importlib.import_module(PKG + '.settings')

LON, LAT = 114.157112, 37.971395
A_WGS = QgsPointXY(LON, LAT)
B_WGS = QgsPointXY(LON + 0.0030, LAT + 0.0025)

results = []


def check(name, ok, detail=''):
    results.append((name, ok, detail))
    print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail))


def shoelace_area_m2(points):
    """独立参照：局部等距投影下的鞋带公式面积（平方米）"""
    lat0 = math.radians(sum(p.y() for p in points) / len(points))
    m_per_deg_lat = 111320.0
    m_per_deg_lon = 111320.0 * math.cos(lat0)
    x0, y0 = points[0].x(), points[0].y()
    xs = [(p.x() - x0) * m_per_deg_lon for p in points]
    ys = [(p.y() - y0) * m_per_deg_lat for p in points]
    acc = 0.0
    for i in range(len(points)):
        j = (i + 1) % len(points)
        acc += xs[i] * ys[j] - xs[j] * ys[i]
    return abs(acc) / 2.0


app = QgsApplication([], True)
app.initQgis()

# ---------------------------------------------------------------- A 计算层
print('=== A. 计算层：分段距离 / 转折角')
two = geodesy.Measurement(A_WGS, B_WGS)
line2 = geodesy.line_measurement([A_WGS, B_WGS])
check('两点折线分段数 = 1', len(line2.segments) == 1, '%d 段' % len(line2.segments))
check('分段距离 == 两点测距',
      abs(line2.segments[0].distance_m - two.distance_m) < 1e-9,
      '%.6f vs %.6f m' % (line2.segments[0].distance_m, two.distance_m))
check('分段方位角 == 两点测距',
      abs(line2.segments[0].bearing_deg - two.bearing_deg) < 1e-9,
      '%.6f vs %.6f°' % (line2.segments[0].bearing_deg, two.bearing_deg))
check('两点折线总长 == 分段和',
      abs(line2.total_m - line2.segments[0].distance_m) < 1e-9,
      '%.6f m' % line2.total_m)

pts3 = [QgsPointXY(LON, LAT), QgsPointXY(LON + 0.003, LAT),
        QgsPointXY(LON + 0.003, LAT + 0.003)]
line3 = geodesy.line_measurement(pts3)
check('三点折线分段数 = 2', len(line3.segments) == 2, '%d 段' % len(line3.segments))
seg_sum = sum(s.distance_m for s in line3.segments)
check('总长 == 各段之和', abs(line3.total_m - seg_sum) < 1e-9,
      '%.6f m' % line3.total_m)

# 重合点：距离 0、方位角 None，且不污染总长
dup = geodesy.line_measurement([A_WGS, QgsPointXY(LON, LAT), B_WGS])
check('重合段标记为退化', dup.segments[0].is_degenerate
      and dup.segments[0].bearing_deg is None)
check('重合段不产生转折角', len(dup.turns) == 0,
      '%d 个转折角' % len(dup.turns))
check('重合段不影响总长', abs(dup.total_m - two.distance_m) < 1e-9,
      '%.6f m' % dup.total_m)

# 转折角方向：正东接正北 = 左转 90°；正东接正南 = 右转 90°
left = geodesy.line_measurement([QgsPointXY(0, 0), QgsPointXY(0.01, 0),
                                 QgsPointXY(0.01, 0.01)])
right = geodesy.line_measurement([QgsPointXY(0, 0), QgsPointXY(0.01, 0),
                                  QgsPointXY(0.01, -0.01)])
check('左转 90°', len(left.turns) == 1 and abs(left.turns[0].turn_deg - 90.0) < 1e-6
      and left.turns[0].direction == '左转',
      '%.3f° %s' % (left.turns[0].turn_deg, left.turns[0].direction))
check('右转 90°', len(right.turns) == 1 and abs(right.turns[0].turn_deg - 90.0) < 1e-6
      and right.turns[0].direction == '右转',
      '%.3f° %s' % (right.turns[0].turn_deg, right.turns[0].direction))
straight = geodesy.line_measurement([QgsPointXY(0, 0), QgsPointXY(0.01, 0),
                                     QgsPointXY(0.02, 0)])
check('直行 0°', len(straight.turns) == 1 and straight.turns[0].direction == '直行',
      '%.3f° %s' % (straight.turns[0].turn_deg, straight.turns[0].direction))

# ---------------------------------------------------------------- B 闭合成环
print('=== B. 闭合成环：周长与面积')
closed = geodesy.line_measurement(pts3, closed=True)
closing = geodesy.distance_meters(pts3[-1], pts3[0])
check('闭合段 = 末点到首点', abs(closed.closing_m - closing) < 1e-9,
      '%.6f m' % closed.closing_m)
check('闭合段作为独立边存在',
      closed.closing_segment is not None
      and abs(closed.closing_segment.distance_m - closing) < 1e-9,
      '%.6f m' % (closed.closing_segment.distance_m
                  if closed.closing_segment else -1))
check('闭合边数 = 开放段 + 1',
      closed.segment_count == 3 and len(closed.all_segments()) == 3,
      'segment_count=%d all=%d' % (closed.segment_count,
                                    len(closed.all_segments())))
check('未闭合无闭合段',
      geodesy.line_measurement(pts3).closing_segment is None
      and geodesy.line_measurement(pts3).segment_count == 2)
check('闭合段两端点正确',
      closed.closing_segment.point_a == pts3[-1]
      and closed.closing_segment.point_b == pts3[0])
check('所有边距离之和 = 周长',
      abs(sum(s.distance_m for s in closed.all_segments())
          - closed.perimeter_m) < 1e-9,
      '%.6f m' % closed.perimeter_m)
check('周长 = 分段和 + 闭合段',
      abs(closed.perimeter_m - (seg_sum + closing)) < 1e-9,
      '%.6f m' % closed.perimeter_m)
check('未闭合周长为 0', geodesy.line_measurement(pts3).perimeter_m == 0.0)
check('未闭合面积为 0', geodesy.line_measurement(pts3).area_m2 == 0.0)

area_ref = shoelace_area_m2(pts3)
check('闭合面积 > 0', closed.area_m2 > 0, '%.1f m²' % closed.area_m2)
check('闭合面积与鞋带公式一致(<1%)',
      abs(closed.area_m2 - area_ref) / max(area_ref, 1.0) < 0.01,
      '%.1f vs %.1f m²' % (closed.area_m2, area_ref))

collinear = [QgsPointXY(LON, LAT), QgsPointXY(LON + 0.004, LAT),
             QgsPointXY(LON + 0.008, LAT)]
col_closed = geodesy.line_measurement(collinear, closed=True)
# 共线三点闭合后面积应接近 0（仅剩椭球闭合路径的极小曲率残差）
check('共线三点闭合面积可忽略', col_closed.area_m2 < 0.01 * area_ref,
      '%.3f m²（参照 %.1f）' % (col_closed.area_m2, area_ref))
check('少于 3 点闭合面积为 0',
      geodesy.line_measurement([A_WGS, B_WGS], closed=True).area_m2 == 0.0)

# 多边形中心（面积质心）
sq = [QgsPointXY(0, 0), QgsPointXY(10, 0), QgsPointXY(10, 10),
      QgsPointXY(0, 10)]
c_sq = geodesy.polygon_center(sq)
check('正方形中心 = 几何中心',
      abs(c_sq.x() - 5.0) < 1e-9 and abs(c_sq.y() - 5.0) < 1e-9,
      '(%.4f, %.4f)' % (c_sq.x(), c_sq.y()))
tri_center = geodesy.polygon_center([QgsPointXY(0, 0), QgsPointXY(9, 0),
                                     QgsPointXY(0, 9)])
check('三角形中心 = 顶点均值（质心）',
      abs(tri_center.x() - 3.0) < 1e-9 and abs(tri_center.y() - 3.0) < 1e-9,
      '(%.4f, %.4f)' % (tri_center.x(), tri_center.y()))
# 中心与顶点顺序无关（顺/逆时针都给同一质心）
rev = geodesy.polygon_center(list(reversed(sq)))
check('中心与顶点绕向无关',
      abs(rev.x() - 5.0) < 1e-9 and abs(rev.y() - 5.0) < 1e-9,
      '(%.4f, %.4f)' % (rev.x(), rev.y()))
# 中心落在多边形内部（凸多边形）
check('凸多边形中心在内部', 0 < c_sq.x() < 10 and 0 < c_sq.y() < 10)
check('单点中心 = 该点',
      geodesy.polygon_center([QgsPointXY(3, 4)]).x() == 3.0)
check('两点中心 = 中点',
      abs(geodesy.polygon_center([QgsPointXY(0, 0),
                                  QgsPointXY(4, 6)]).x() - 2.0) < 1e-9)
col_center = geodesy.polygon_center(collinear)
check('共线点中心退回顶点均值',
      abs(col_center.x() - (sum(p.x() for p in collinear) / 3.0)) < 1e-9,
      '(%.6f, %.6f)' % (col_center.x(), col_center.y()))

# ---------------------------------------------------------------- C 汇总文本
print('=== C. 汇总文本（不含方位角）')
for name, m in (('未闭合', line3), ('闭合', closed)):
    lines = m.summary_lines()
    joined = ' '.join(lines)
    check('%s 汇总不含方位角' % name, '方位角' not in joined, joined[:60])
    check('%s 汇总含长度信息' % name,
          ('总长' in joined) or ('周长' in joined), joined[:60])
check('闭合汇总含周长与面积',
      any('周长' in t for t in closed.summary_lines())
      and any('面积' in t for t in closed.summary_lines()))

# ---------------------------------------------------------------- D 设置
print('=== D. 设置：标签模式')
s = settings_mod.Settings()
check('标签模式默认 both', s.line_label_mode == 'both', s.line_label_mode)
for mode in ('segments', 'total', 'both'):
    s.line_label_mode = mode
    check('标签模式可写读 %s' % mode, s.line_label_mode == mode, s.line_label_mode)
s.line_label_mode = 'nonsense'
check('非法标签模式回退 both', s.line_label_mode == 'both', s.line_label_mode)

check('分段字号默认 8', s.line_segment_font_size == 8,
      str(s.line_segment_font_size))
s.line_segment_font_size = 10
check('分段字号可写读', s.line_segment_font_size == 10,
      str(s.line_segment_font_size))
s.line_segment_font_size = 1
check('分段字号下界 6', s.line_segment_font_size == 6,
      str(s.line_segment_font_size))
s.line_segment_font_size = 99
check('分段字号上界 14', s.line_segment_font_size == 14,
      str(s.line_segment_font_size))
s.line_segment_font_size = 8

check('隐藏分段默认关闭', s.line_hide_segments_when_closed is False,
      str(s.line_hide_segments_when_closed))
s.line_hide_segments_when_closed = True
check('隐藏分段可写读', s.line_hide_segments_when_closed is True,
      str(s.line_hide_segments_when_closed))
s.line_hide_segments_when_closed = False

# ---------------------------------------------------------------- E 设置对话框
print('=== E. 设置对话框')
try:
    from qgis.PyQt.QtWidgets import QApplication
    dialog_mod = importlib.import_module(PKG + '.settings_dialog')
    dlg = dialog_mod.SettingsDialog(None)
    combo = dlg.combo_line_label
    check('对话框标签下拉有 3 项', combo.count() == 3, '%d 项' % combo.count())
    check('对话框默认值为 both', combo.currentData() == 'both',
          str(combo.currentData()))
    check('对话框字号控件默认 8', dlg.spin_segment_font.value() == 8,
          str(dlg.spin_segment_font.value()))
    check('对话框隐藏分段复选框默认未勾选',
          dlg.check_hide_segments.isChecked() is False)
    dlg.check_hide_segments.setChecked(True)
    dlg._accept_settings()
    check('对话框保存隐藏分段选项',
          s.line_hide_segments_when_closed is True)
    dlg.check_hide_segments.setChecked(False)    # 复位控件，避免下次保存又写 True
    idx = combo.findData('segments')
    combo.setCurrentIndex(max(0, idx))
    dlg._accept_settings()
    check('对话框保存标签模式', s.line_label_mode == 'segments', s.line_label_mode)
    check('对话框复位后隐藏分段为关闭',
          s.line_hide_segments_when_closed is False)
    s.line_label_mode = 'both'          # 不改动用户实际设置
    check('对话框恢复默认值', s.line_label_mode == 'both', s.line_label_mode)
    dlg.close()
except Exception as e:
    check('设置对话框可构建', False, repr(e))

# ---------------------------------------------------------------- F 工具端到端
print('=== F. 工具端到端（无头画布）')
canvas = QgsMapCanvas()
canvas.resize(800, 600)
canvas.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
tr = QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),
                            QgsCoordinateReferenceSystem('EPSG:3857'),
                            QgsProject.instance())
center = tr.transform(QgsPointXY(LON, LAT))
canvas.setExtent(QgsRectangle(center.x() - 5000, center.y() - 5000,
                              center.x() + 5000, center.y() + 5000))

tool = line_tool.LineMeasureTool(canvas, None)
check('工具初始状态干净', tool.points == [] and not tool.closed
      and tool.labels == [])


def click(x, y, button=Qt.MouseButton.LeftButton):
    event = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(x, y),
                        QPointF(x, y), button, button,
                        Qt.KeyboardModifier.NoModifier)
    tool.canvasReleaseEvent(event)


def press(key):
    event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    tool.keyPressEvent(event)


click(150, 450)
check('点击第 1 点', len(tool.points) == 1, '%d 点' % len(tool.points))
click(400, 450)
click(400, 200)
check('点击到 3 个节点', len(tool.points) == 3, '%d 点' % len(tool.points))

wgs_pts = tool._wgs_points()
check('画布坐标正确转换到 WGS84',
      all(abs(p.x() - LON) < 0.05 and abs(p.y() - LAT) < 0.05 for p in wgs_pts),
      'lon %.4f~%.4f lat %.4f~%.4f'
      % (min(p.x() for p in wgs_pts), max(p.x() for p in wgs_pts),
         min(p.y() for p in wgs_pts), max(p.y() for p in wgs_pts)))
measure = tool._measurement()
check('折线总长为合理正值', 0 < measure.total_m < 20000,
      '%.3f m' % measure.total_m)
check('工具总长 == 计算层总长',
      abs(measure.total_m - geodesy.line_measurement(wgs_pts).total_m) < 1e-9,
      '%.6f m' % measure.total_m)

# 标签数量随显示模式变化
def label_count():
    return len(tool.labels)


tool.settings.line_label_mode = 'segments'
tool._rebuild_labels()
check('分段模式标签数 = 2（3 点）', label_count() == 2, '%d 个' % label_count())
tool.settings.line_label_mode = 'total'
tool._rebuild_labels()
check('汇总模式标签数 = 1（末点）', label_count() == 1, '%d 个' % label_count())
tool.settings.line_label_mode = 'both'
tool._rebuild_labels()
check('分段+汇总标签数 = 2', label_count() == 2, '%d 个' % label_count())
last_lines = tool.labels[-1].lines
check('末点标签含总长', any('总长' in t for t in last_lines), str(last_lines))
check('标签文字不含方位角',
      not any('方位角' in t for t in last_lines), str(last_lines))

# C 键：3 点前拒绝，3 点后可闭合
tool.points = [QgsPointXY(0, 0)]
press(Qt.Key.Key_C)
check('不足 3 点拒绝闭合', not tool.closed, 'closed=%s' % tool.closed)
tool.reset_all()
click(150, 450)
click(400, 450)
click(400, 200)
press(Qt.Key.Key_C)
check('C 键开启闭合', tool.closed, 'closed=%s' % tool.closed)
m_closed = tool._measurement()
check('闭合后末点标签含周长',
      any('周长' in t for t in tool.labels[-1].lines),
      str(tool.labels[-1].lines))
check('闭合后周长 = 总长',
      abs(m_closed.perimeter_m - m_closed.total_m) < 1e-9,
      '%.3f m' % m_closed.total_m)
check('闭合后面积 > 0', m_closed.area_m2 > 0, '%.1f m²' % m_closed.area_m2)

# 闭合后周长/面积标签锚在图形中心（画布坐标）
center_expect = geodesy.polygon_center(tool.points)
center_label = tool.labels[-1] if tool.labels else None
check('闭合后标签数 = 每条边 + 中心汇总',
      len(tool.labels) == 4, '%d 个' % len(tool.labels))
check('闭合后汇总标签在图形中心',
      center_label is not None
      and abs(center_label.map_point.x() - center_expect.x()) < 1e-6
      and abs(center_label.map_point.y() - center_expect.y()) < 1e-6,
      '标签 (%.2f, %.2f) vs 中心 (%.2f, %.2f)'
      % (center_label.map_point.x() if center_label else -1,
         center_label.map_point.y() if center_label else -1,
         center_expect.x(), center_expect.y()))
check('中心标签不与任何节点重合',
      center_label is not None
      and all(abs(center_label.map_point.x() - p.x()) > 1.0
              or abs(center_label.map_point.y() - p.y()) > 1.0
              for p in tool.points),
      '(%.2f, %.2f)' % (center_label.map_point.x(),
                        center_label.map_point.y()))
check('末点不再挂汇总标签',
      all('周长' not in t for label in tool.labels[:-1] for t in label.lines))

# 闭合后分段标签：纯文本（无气泡）+ 小字号 + 落在各边中点（含闭合段）
seg_labels = tool.labels[:-1]
check('闭合后分段标签为纯文本', all(lb.plain_text for lb in seg_labels),
      'plain=%s' % [lb.plain_text for lb in seg_labels])
check('闭合后分段标签使用小字号',
      all(lb.font.pointSize() == tool.settings.line_segment_font_size
          for lb in seg_labels),
      '字号=%s' % [lb.font.pointSize() for lb in seg_labels])

# 3 个点闭合 → 3 条边（2 条开放段 + 1 条闭合段），每条边都要有长度
check('闭合后边数含闭合段 = 3', len(seg_labels) == 3,
      '%d 条边标签' % len(seg_labels))
m_closed_check = tool._measurement()
edge_texts = [lb.lines[0] for lb in seg_labels]
check('闭合段长度已标注',
      m_closed_check.closing_segment.distance_text in edge_texts,
      '闭合段 %s；标签 %s' % (m_closed_check.closing_segment.distance_text,
                             edge_texts))
check('闭合段标签数量 = measurement 边数',
      len(seg_labels) == m_closed_check.segment_count == 3,
      '%d vs %d' % (len(seg_labels), m_closed_check.segment_count))

# 每条边标签都应落在对应边的中点
expected_mids = []
for idx in range(1, len(tool.points)):
    a, b = tool.points[idx - 1], tool.points[idx]
    expected_mids.append(((a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0))
a, b = tool.points[-1], tool.points[0]
expected_mids.append(((a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0))  # 闭合段
midpoints_ok = True
for lb, (mx, my) in zip(seg_labels, expected_mids):
    if abs(lb.map_point.x() - mx) > 1e-6 or abs(lb.map_point.y() - my) > 1e-6:
        midpoints_ok = False
check('闭合后每条边标签落在该边中点（含闭合段）', midpoints_ok,
      '%d 条边' % len(seg_labels))
check('中心标签仍是气泡样式', center_label is not None
      and not center_label.plain_text)

# 未闭合时总长仍在末点
press(Qt.Key.Key_C)
check('C 键取消闭合', not tool.closed, 'closed=%s' % tool.closed)
check('取消闭合后无中心标签', len(tool.labels) == 2,
      '%d 个' % len(tool.labels))
last_label = tool.labels[-1]
check('未闭合总长标在末点',
      abs(last_label.map_point.x() - tool.points[-1].x()) < 1e-9
      and abs(last_label.map_point.y() - tool.points[-1].y()) < 1e-9
      and any('总长' in t for t in last_label.lines),
      '(%.2f, %.2f) %s' % (last_label.map_point.x(),
                           last_label.map_point.y(), last_label.lines))

# 只显示分段时（不含汇总），闭合也不画中心标签
tool.settings.line_label_mode = 'segments'
press(Qt.Key.Key_C)
check('分段模式下闭合无中心汇总标签',
      not any('周长' in t for label in tool.labels for t in label.lines),
      '%d 个标签' % len(tool.labels))
tool.settings.line_label_mode = 'both'

# 隐藏分段选项：闭合后只留中心周长/面积（放在 F 段末，避免打断取点流程）
# 重合点击被忽略（点在第 3 个节点用过的同一像素上）
before = len(tool.points)
click(400, 200)
check('重合点击被忽略', len(tool.points) == before,
      '%d -> %d' % (before, len(tool.points)))

# Delete 撤销
press(Qt.Key.Key_Delete)
check('Delete 撤销最后一个节点', len(tool.points) == before - 1,
      '%d 点' % len(tool.points))

# 结束信号
got = []
tool.lineDone.connect(lambda m: got.append(m))
try:
    tool._finish()
    check('结束发出 lineDone', len(got) == 1 and got[0].point_count == len(tool.points),
          '%d 次' % len(got))
except Exception as e:
    check('结束发出 lineDone', False, repr(e))

# reset_all
tool.reset_all()
check('reset_all 清空折线与标签',
      tool.points == [] and tool.labels == [] and not tool.closed)

# ---------------------------------------------------------------- F3 隐藏分段
print('=== F3. 闭合后隐藏分段距离（只留中心汇总）')
tool.settings.line_label_mode = 'both'
tool.settings.line_hide_segments_when_closed = True
click(150, 450)
click(400, 450)
click(400, 200)
tool.closed = True
tool._rebuild_labels()
hidden_labels = tool.labels
check('隐藏分段后闭合只有 1 个标签', len(hidden_labels) == 1,
      '%d 个' % len(hidden_labels))
check('隐藏分段后只留中心汇总',
      len(hidden_labels) == 1
      and any('周长' in t for t in hidden_labels[0].lines)
      and not hidden_labels[0].plain_text,
      str(hidden_labels[0].lines) if hidden_labels else 'none')
hid_center = geodesy.polygon_center(tool.points)
check('隐藏分段后汇总仍在图形中心',
      abs(hidden_labels[0].map_point.x() - hid_center.x()) < 1e-6
      and abs(hidden_labels[0].map_point.y() - hid_center.y()) < 1e-6)
check('隐藏分段后无任何分段距离文字',
      not any('米' in t or '公里' in t
              for label in hidden_labels for t in label.lines
              if '周长' not in t and '面积' not in t),
      str([lb.lines for lb in hidden_labels]))

# 模式为「只显示每段距离」+ 隐藏分段 → 强制显示中心汇总（不能一片空白）
tool.settings.line_label_mode = 'segments'
tool._rebuild_labels()
check('分段模式+隐藏分段仍显示中心汇总',
      len(tool.labels) == 1
      and any('周长' in t for t in tool.labels[0].lines),
      '%d 个标签' % len(tool.labels))

# 未闭合时隐藏选项不生效
tool.settings.line_label_mode = 'both'
tool.closed = False
tool._rebuild_labels()
check('未闭合时隐藏选项不生效',
      any('总长' in t for label in tool.labels for t in label.lines)
      and len(tool.labels) >= 2,
      '%d 个标签' % len(tool.labels))

tool.settings.line_hide_segments_when_closed = False
tool.reset_all()

# ---------------------------------------------------------------- F2 双击闭合
print('=== F2. 双击左键自动闭合成环')


def mouse(kind, x, y):
    return QMouseEvent(kind, QPointF(x, y), QPointF(x, y),
                       Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)


def double_click(x, y):
    """模拟完整双击序列：释放(第一击) → 双击 → 释放(第二击)"""
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y))
    tool.canvasDoubleClickEvent(mouse(QEvent.Type.MouseButtonDblClick, x, y))
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y))


# 双击在空白处：应闭合，且不残留双击第一击误加的节点
tool.reset_all()
click(150, 450)
click(400, 450)
click(400, 200)
got_dbl = []
try:
    tool.lineDone.disconnect()
except (TypeError, RuntimeError):
    pass
tool.lineDone.connect(lambda m: got_dbl.append(m))
double_click(500, 300)
check('双击闭合不残留误加节点', len(tool.points) == 3,
      '%d 点' % len(tool.points))
check('双击后自动闭合', tool.closed, 'closed=%s' % tool.closed)
m_dbl = tool._measurement()
check('双击闭合算出周长与面积',
      m_dbl.perimeter_m > 0 and m_dbl.area_m2 > 0,
      '周长 %.1f m 面积 %.1f m²' % (m_dbl.perimeter_m, m_dbl.area_m2))
check('双击闭合末点标签含周长',
      any('周长' in t for t in tool.labels[-1].lines),
      str(tool.labels[-1].lines))
check('双击闭合发出 lineDone', len(got_dbl) == 1 and got_dbl[0].closed,
      '%d 次' % len(got_dbl))

# 双击正好落在末点上：不应误删该合法末点
tool.reset_all()
click(150, 450)
click(400, 450)
click(400, 200)
double_click(400, 200)
check('双击落在末点不误删节点', len(tool.points) == 3,
      '%d 点' % len(tool.points))
check('双击落在末点仍能闭合', tool.closed, 'closed=%s' % tool.closed)

# 少于 3 点双击：提示且不闭合
tool.reset_all()
click(150, 450)
double_click(300, 300)
check('少于 3 点双击不闭合', not tool.closed, 'closed=%s' % tool.closed)

# ---------------------------------------------------------------- G 注册
print('=== G. 插件注册')
try:
    plugin_mod = importlib.import_module(PKG + '.plugin')
    check('plugin.py 已接入 LineMeasureTool',
          plugin_mod.LineMeasureTool is line_tool.LineMeasureTool)
except Exception as e:
    check('plugin.py 已接入 LineMeasureTool', False, repr(e))

print()
failed = [r for r in results if not r[1]]
print('=== 汇总: %d/%d PASS' % (len(results) - len(failed), len(results)))
for name, ok, detail in results:
    if not ok:
        print('  FAILED:', name, detail)

app.exitQgis()
sys.exit(1 if failed else 0)
