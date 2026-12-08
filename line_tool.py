# -*- coding: utf-8 -*-
"""
line_tool.py - 地图上多点线段测量（折线）

交互：
    左键点取     依次添加折线节点 P1…Pn，每点一个标记
    移动鼠标     实时预览「末点 → 光标」的线段，标签显示该段距离
    左键（已有点） 继续追加节点（不清空，与两点测距的「重新开始」区分）
    双击左键     自动把末点连回首点闭合成环，算周长与面积，然后结束
    C 键         切换「闭合成环」（闭合后算周长与面积，至少 3 个点才有意义）
    右键 / Esc    结束取点，保留已画折线
    Delete       撤销最后一个节点

标签只显示距离，不显示方位角；显示模式（分段 / 汇总 / 分段+汇总）
在「插件设置… → 显示样式」里切换。未闭合时总长标在末点，
闭合成环后周长/面积标在图形的中心。
"""

import time

from qgis.core import QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont

from . import geodesy
from .label_item import MeasureLabelItem
from .settings import Settings

# 重合点判定阈值（米）：小于该距离视为同一个点，忽略本次点击
_DUPLICATE_EPS_M = 1e-6

# 双击判定：两次左键释放间隔（秒）与位置容差
# 双击会先触发一次「左键释放」加点，再触发双击事件；这里用它把误加的节点撤掉。
_DOUBLE_CLICK_S = 0.5
_DOUBLE_CLICK_TOL_M = 5.0
_DOUBLE_CLICK_PX = 12


class LineMeasureTool(QgsMapToolEmitPoint):
    """多点折线测量地图工具（结果直接标注在地图上）"""

    lineDone = pyqtSignal(object)      # geodesy.LineMeasurement
    cleared = pyqtSignal()

    def __init__(self, canvas, iface=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.iface = iface
        self.settings = Settings()

        self.points = []               # 折线节点（画布坐标）
        self.closed = False            # 是否闭合成环

        # 双击判定状态：最近一次左键释放的时间戳与画布位置、是否真的加了点，
        # 以及是否正在收尾
        self._last_left_release_ts = 0.0
        self._last_left_release_pos = None
        self._last_release_added = False
        self._finishing = False

        # 折线
        self.line_rb = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)

        # 预览线段（末点 → 光标），虚线，和已定折线区分
        self.preview_rb = QgsRubberBand(self.canvas,
                                        QgsWkbTypes.GeometryType.LineGeometry)
        self.preview_rb.setLineStyle(Qt.PenStyle.DashLine)

        # 节点标记
        self.marker_rb = QgsRubberBand(self.canvas,
                                       QgsWkbTypes.GeometryType.PointGeometry)
        self.marker_rb.setIconSize(11)
        self.marker_rb.setWidth(2)

        # 各节点标签（随显示模式增减）
        self.labels = []
        # 预览线段标签
        self.preview_label = MeasureLabelItem(self.canvas)

        # 画布每次重绘后同步所有标签位置（缩放/平移时贴住锚点）
        try:
            self.canvas.mapCanvasRefresh.connect(self._on_canvas_refresh)
        except (AttributeError, TypeError):
            self.canvas.renderComplete.connect(self._on_canvas_refresh)

        self._toast = _Toast(iface)

    # ---------- 生命周期 ----------
    def _apply_styles(self):
        """从设置读测距线颜色/粗细/透明度（折线复用测距样式）"""
        color = self.settings.measure_qcolor()
        try:
            self.line_rb.setColor(color)
            self.line_rb.setWidth(max(1, self.settings.measure_width))
            self.marker_rb.setColor(color)
            # 预览线用同一颜色、降低不透明度，避免和已定折线混淆
            preview = QColor(color)
            preview.setAlpha(max(60, min(200, color.alpha() // 2)))
            self.preview_rb.setColor(preview)
            self.preview_rb.setWidth(max(1, self.settings.measure_width))
        except (AttributeError, TypeError, RuntimeError):
            pass

    def activate(self):
        super().activate()
        self._apply_styles()
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._toast.hint('左键依次点取节点；双击左键闭合成环并算面积，右键结束')

    def deactivate(self):
        self._toast.clear()
        super().deactivate()

    def reset_all(self):
        """清除整条折线与全部标签，回到干净状态"""
        self.points = []
        self.closed = False
        self._last_left_release_ts = 0.0
        self._last_left_release_pos = None
        self._last_release_added = False
        self._finishing = False
        for rb in (self.line_rb, self.preview_rb, self.marker_rb):
            rb.reset(QgsWkbTypes.GeometryType.UnknownGeometry)
        self._clear_labels()
        self.preview_label.clear()
        self.canvas.refresh()
        self.cleared.emit()

    def clear_all(self):
        self.reset_all()

    # ---------- 坐标换算 ----------
    def _to_wgs84(self, point):
        crs = self.canvas.mapSettings().destinationCrs()
        return geodesy.to_wgs84(point, crs)

    def _wgs_points(self):
        return [self._to_wgs84(p) for p in self.points]

    def _measurement(self):
        return geodesy.line_measurement(self._wgs_points(), closed=self.closed)

    # ---------- 绘制 ----------
    def _draw_line(self):
        self.line_rb.reset(QgsWkbTypes.GeometryType.LineGeometry)
        for point in self.points:
            self.line_rb.addPoint(point, True)
        if self.closed and len(self.points) >= 2:
            self.line_rb.addPoint(self.points[0], True)
        self.line_rb.show()

    def _draw_markers(self):
        self.marker_rb.reset(QgsWkbTypes.GeometryType.PointGeometry)
        for point in self.points:
            self.marker_rb.addPoint(point, True)
        self.marker_rb.show()

    def _draw_preview(self, cursor_point):
        """画「末点 → 光标」的预览线段并更新预览标签"""
        if not self.points:
            self.preview_rb.reset(QgsWkbTypes.GeometryType.UnknownGeometry)
            self.preview_label.clear()
            return

        self.preview_rb.reset(QgsWkbTypes.GeometryType.LineGeometry)
        self.preview_rb.addPoint(self.points[-1])
        self.preview_rb.addPoint(cursor_point)
        self.preview_rb.show()

        try:
            last_wgs = self._to_wgs84(self.points[-1])
            cursor_wgs = self._to_wgs84(cursor_point)
            dist = geodesy.distance_meters(last_wgs, cursor_wgs)
            self.preview_label.set_label(
                cursor_point, [geodesy.format_distance(dist)])
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass

    def _clear_labels(self):
        for label in self.labels:
            try:
                self.canvas.scene().removeItem(label)
            except (AttributeError, TypeError, RuntimeError):
                pass
            try:
                label.clear()
            except (AttributeError, RuntimeError):
                pass
        self.labels = []

    def _on_canvas_refresh(self):
        for label in self.labels:
            try:
                label.updatePosition()
            except (AttributeError, RuntimeError):
                pass
        try:
            self.preview_label.updatePosition()
        except (AttributeError, RuntimeError):
            pass

    # ---------- 标签 ----------
    def _total_label_lines(self, measurement):
        """汇总标签：只显示长度/面积，不显示方位角

        未闭合时是「总长」，放在末点；闭合时是「周长 + 面积」，放在图形中心。
        """
        if measurement.closed:
            lines = [f'周长 {measurement.total_text}']
            if measurement.area_m2 > 0:
                lines.append(f'面积 {measurement.area_text}')
            return lines
        return [f'总长 {measurement.total_text}']

    def _polygon_center_canvas(self):
        """闭合图形的中心（画布坐标）

        直接在画布坐标系内算面积质心，这样在投影坐标下也是图形的视觉中心，
        而不是「经纬度质心再转回画布」的偏差。
        """
        return geodesy.polygon_center(self.points)

    def _segment_midpoint(self, index):
        """第 index 段（i-1 → i）的中点，画布坐标

        闭合后的分段距离标在线段中点，比挂在节点上更贴合线段本身，
        也不会和节点标记挤在一起。
        """
        a = self.points[index - 1]
        b = self.points[index]
        return QgsPointXY((a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0)

    def _closing_midpoint(self):
        """闭合段（末点 → 首点）的中点，画布坐标"""
        a = self.points[-1]
        b = self.points[0]
        return QgsPointXY((a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0)

    def _edge_labels(self, measurement):
        """所有边（闭合时含闭合段）的 (中点画布坐标, 距离文字)

        闭合段容易漏标：它是末点连回首点的最后一条边，不属于 points 之间
        的相邻段，因此单独补上，保证闭合图形每条边都有长度。
        """
        items = []
        for i in range(len(self.points) - 1):
            items.append((self._segment_midpoint(i + 1),
                          measurement.segments[i].distance_text))
        if self.closed and measurement.closing_segment is not None:
            items.append((self._closing_midpoint(),
                          measurement.closing_segment.distance_text))
        return items

    def _rebuild_labels(self):
        """按当前显示模式重建标签

        未闭合：分段距离 + 总长都挂在节点上（气泡样式，便于跟随取点）。
        闭合成环：每条边（含末点→首点的闭合段）的距离标在线段中点的小号
                  纯文本上，周长/面积气泡放在图形中心，避免多个气泡挤出
                  画面、遮挡图斑。若开启了「闭合后隐藏分段距离」，
                  则只保留中心汇总。
        """
        self._clear_labels()
        if len(self.points) < 2:
            return

        measurement = self._measurement()
        mode = self.settings.line_label_mode
        last_index = len(self.points) - 1

        # 闭合后是否显示分段距离
        hide_segments = (self.closed
                         and self.settings.line_hide_segments_when_closed)
        show_segments = mode in ('segments', 'both') and not hide_segments

        # 中心汇总：闭合时按模式显示；若分段被隐藏，则强制显示，
        # 否则「只显示每段距离 + 隐藏分段」会让图面一片空白
        show_center_total = self.closed and (mode in ('total', 'both')
                                             or hide_segments)

        if self.closed:
            # 闭合：每条边（含闭合段）的距离标在线段中点，小字纯文本
            if show_segments:
                for midpoint, text in self._edge_labels(measurement):
                    label = MeasureLabelItem(self.canvas)
                    label.set_plain_text(True, font=self._segment_font())
                    label.set_label(midpoint, [text])
                    self.labels.append(label)
        else:
            # 未闭合：分段挂节点，末点附总长
            for i, point in enumerate(self.points):
                lines = []
                if show_segments and i > 0:
                    lines.append(measurement.segments[i - 1].distance_text)
                if mode in ('total', 'both') and i == last_index:
                    lines.extend(self._total_label_lines(measurement))
                if not lines:
                    continue
                label = MeasureLabelItem(self.canvas)
                # 上下交替，避免相邻节点的标签叠在一起
                label.set_label(point, lines, align_above=(i % 2 == 0))
                self.labels.append(label)

        # 闭合成环：周长/面积标签锚在图形中心
        if show_center_total:
            label = MeasureLabelItem(self.canvas)
            label.set_label(self._polygon_center_canvas(),
                            self._total_label_lines(measurement),
                            align_above=True)
            self.labels.append(label)

    def _segment_font(self):
        """闭合后分段标签用的小字号（比气泡标签小一号，不抢主体）"""
        try:
            size = max(6, int(self.settings.line_segment_font_size))
        except (AttributeError, TypeError, ValueError):
            size = 8
        font = QFont('Microsoft YaHei', size)
        font.setBold(True)
        return font

    # ---------- 事件 ----------
    def canvasMoveEvent(self, event):
        if not self.points:
            return
        self._draw_preview(self.toMapCoordinates(event.pos()))
        self.canvas.refresh()

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self._finish()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return

        # 双击收尾过程中，忽略随后的左键释放（避免再插一个赘余节点）
        if self._finishing:
            return

        now = time.time()
        pos = event.pos()
        self._last_release_added = False

        # 双击的第二击：与上一次左键释放间隔很近、位置几乎相同 → 不加点，
        # 交给 canvasDoubleClickEvent 去闭合成环
        if (self._last_left_release_ts
                and self._last_left_release_pos is not None
                and (now - self._last_left_release_ts) < _DOUBLE_CLICK_S
                and abs(pos.x() - self._last_left_release_pos.x()) <= _DOUBLE_CLICK_PX
                and abs(pos.y() - self._last_left_release_pos.y()) <= _DOUBLE_CLICK_PX):
            self._last_left_release_ts = now
            self._last_left_release_pos = pos
            return

        self._last_left_release_ts = now
        self._last_left_release_pos = pos

        point = self.toMapCoordinates(event.pos())

        # 与上一点重合：忽略，避免产生零长度线段
        if self.points:
            try:
                if geodesy.distance_meters(self._to_wgs84(self.points[-1]),
                                           self._to_wgs84(point)) < _DUPLICATE_EPS_M:
                    self._toast.hint('该点与上一点重合，已忽略')
                    return
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass

        self.points.append(point)
        self._last_release_added = True
        self._draw_line()
        self._draw_markers()
        self._rebuild_labels()
        self.canvas.refresh()

        try:
            measurement = self._measurement()
            if self.closed:
                text = f'第 {len(self.points)} 点（闭合）：{measurement.total_text}'
            else:
                text = f'第 {len(self.points)} 点：{measurement.total_text}'
            self._toast.hint(text)
        except Exception as e:
            print(f'[多点线段测量] 计算失败: {e}')
            self._toast.hint('计算失败，请重试')

    def canvasDoubleClickEvent(self, event):
        """双击左键：自动把末点连回首点闭合成环，算周长与面积后结束

        双击会先触发一次「左键释放」加点，再触发本事件；这里先把那次
        误加的节点撤掉（仅当它就在双击位置且是刚加的），再闭合收尾。
        """
        if event.button() != Qt.MouseButton.LeftButton:
            return

        now = time.time()
        if (self._last_left_release_ts and self._last_release_added and self.points
                and (now - self._last_left_release_ts) < _DOUBLE_CLICK_S):
            try:
                dbl_map = self.toMapCoordinates(event.pos())
                if geodesy.distance_meters(self._to_wgs84(self.points[-1]),
                                           self._to_wgs84(dbl_map)) < _DOUBLE_CLICK_TOL_M:
                    self.points.pop()
                    self._draw_line()
                    self._draw_markers()
                    self._rebuild_labels()
                    self.canvas.refresh()
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass

        self._finishing = True
        if len(self.points) < 3:
            self._finishing = False
            self._toast.hint('闭合成环至少需要 3 个点')
            return

        self.closed = True
        self._draw_line()
        self._draw_markers()
        self._rebuild_labels()
        self.canvas.refresh()
        self._finish()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._finish()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self.points:
                self.points.pop()
                if not self.points:
                    self.closed = False
                self._draw_line()
                self._draw_markers()
                self._rebuild_labels()
                self.canvas.refresh()
                self._toast.hint('已撤销最后一个节点')
            return
        if event.key() in (Qt.Key.Key_C, Qt.Key.Key_C):
            self._toggle_closed()
            return
        super().keyPressEvent(event)

    def _toggle_closed(self):
        """C 键切换闭合成环"""
        if self.closed:
            self.closed = False
            self._toast.hint('已取消闭合')
        else:
            if len(self.points) < 3:
                self._toast.hint('闭合成环至少需要 3 个点')
                return
            self.closed = True
            self._toast.hint('已开启闭合，将计算周长与面积')
        self._draw_line()
        self._rebuild_labels()
        self.canvas.refresh()

    def _finish(self):
        """右键/Esc：结束本次取点，保留已画折线"""
        self.preview_rb.reset(QgsWkbTypes.GeometryType.UnknownGeometry)
        self.preview_label.clear()
        if len(self.points) >= 2:
            try:
                measurement = self._measurement()
                self._toast.hint('\n'.join(measurement.summary_lines()), duration=6)
                self.lineDone.emit(measurement)
            except Exception as e:
                print(f'[多点线段测量] 汇总失败: {e}')
                self._toast.hint('计算失败，请重试')
        self._toast.clear()
        self.canvas.unsetMapTool(self)


class _Toast(object):
    """在地图消息栏短暂显示操作提示（没有 iface 时静默）"""

    def __init__(self, iface):
        self.iface = iface

    def hint(self, text, duration=3):
        if self.iface is None:
            return
        try:
            self.iface.messageBar().pushMessage(
                '多点线段测量', text, level=0, duration=duration)
        except (AttributeError, TypeError):
            pass

    def clear(self):
        pass
