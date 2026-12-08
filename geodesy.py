# -*- coding: utf-8 -*-
"""
geodesy.py - 距离与方位角计算

设计要点：
1. 距离用 QgsDistanceArea 在 WGS84 椭球面上计算（measureLine），
   不自己写 haversine——椭球面才和 QGIS 自带测量工具一致。
2. 方位角用 QgsDistanceArea.bearing()，它返回的是【弧度】不是度，
   而且向西会给出负值（例如正西 = -1.5708），必须归一化到 [0, 360)。
3. 方位角是"起点的大圆初始方位角"：从 A 出发沿大圆走向 B 时的初始航向，
   以真北为 0°、顺时针增加。这与导航/通信里说的方位角含义一致。

本文件同时提供多点折线测量（LineMeasurement）：分段距离/方位角、
中间节点的转折角、闭合时的周长与椭球面积。
"""

import math

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsPointXY,
    QgsProject,
    QgsUnitTypes,
)

WGS84 = 'EPSG:4326'

# 中文方位描述，按 22.5° 一个扇区（共 16 个）
#
# 命名规则：四个正方向用单字（北/东/南/西），四个斜方向用"东北"这类组合词，
# 中间那 8 个方向用"从主方向偏向次方向"的说法，例如 112.5° 是「东偏南」
# （正东往南偏 22.5°）。
#
# 不用英文的增减译法（如 "east-southeast" → 东东南），那种说法中文里不自然。
_COMPASS_16 = (
    '北',    #   0.0°  北偏东   22.5°
    '北偏东',
    '东北',  #  45.0°  东偏北   67.5°
    '东偏北',
    '东',    #  90.0°  东偏南  112.5°
    '东偏南',
    '东南',  # 135.0°  南偏东  157.5°
    '南偏东',
    '南',    # 180.0°  南偏西  202.5°
    '南偏西',
    '西南',  # 225.0°  西偏南  247.5°
    '西偏南',
    '西',    # 270.0°  西偏北  292.5°
    '西偏北',
    '西北',  # 315.0°  北偏西  337.5°
    '北偏西',
)


def make_distance_area(crs_authid=WGS84, ellipsoid='WGS84'):
    """构造在指定地理坐标系上做椭球计算的 QgsDistanceArea"""
    area = QgsDistanceArea()
    area.setSourceCrs(QgsCoordinateReferenceSystem(crs_authid),
                      QgsProject.instance().transformContext())
    area.setEllipsoid(ellipsoid)
    return area


def normalize_bearing(degrees):
    """把任意角度归一化到 [0, 360)"""
    return degrees % 360.0


def compass_label(bearing_deg):
    """方位角 -> 16 方位中文描述"""
    index = int((normalize_bearing(bearing_deg) + 11.25) // 22.5) % 16
    return _COMPASS_16[index]


def initial_bearing(point_a, point_b):
    """计算 A 到 B 的大圆初始方位角（度，真北为 0，顺时针）

    优先用 QgsDistanceArea.bearing()（椭球面），失败时回退到球面公式。
    注意 bearing() 返回弧度且可能为负，这里统一转成 [0, 360) 的度。
    """
    area = make_distance_area()
    try:
        radians = area.bearing(point_a, point_b)
        return normalize_bearing(math.degrees(radians))
    except Exception:
        return normalize_bearing(_spherical_bearing(point_a, point_b))


def _spherical_bearing(point_a, point_b):
    """球面大圆初始方位角（度），作为 bearing() 不可用时的后备"""
    lat1 = math.radians(point_a.y())
    lon1 = math.radians(point_a.x())
    lat2 = math.radians(point_b.y())
    lon2 = math.radians(point_b.x())

    delta_lon = lon2 - lon1
    y = math.sin(delta_lon) * math.cos(lat2)
    x = (math.cos(lat1) * math.sin(lat2)
         - math.sin(lat1) * math.cos(lat2) * math.cos(delta_lon))
    if x == 0 and y == 0:
        return 0.0
    return math.degrees(math.atan2(y, x))


def reverse_bearing(point_a, point_b):
    """B 到 A 的方位角（终点反方位角）"""
    return initial_bearing(point_b, point_a)


def distance_meters(point_a, point_b, crs_authid=WGS84, ellipsoid='WGS84'):
    """两点椭球面距离（米）"""
    area = make_distance_area(crs_authid, ellipsoid)
    return area.measureLine(point_a, point_b)


def format_distance(meters):
    """按数量级自动选择可读单位"""
    if meters < 1000:
        return f'{meters:.1f} 米'
    if meters < 1_000_000:
        return f'{meters / 1000.0:.3f} 公里'
    return f'{meters / 1_000_000.0:.3f} 千公里'


def convert_distance(meters, unit_code):
    """把米换算成指定单位"""
    area = make_distance_area()
    return area.convertLengthMeasurement(meters, unit_code)


DISTANCE_UNITS = (
    ('米', QgsUnitTypes.DistanceMeters),
    ('公里', QgsUnitTypes.DistanceKilometers),
    ('英尺', QgsUnitTypes.DistanceFeet),
    ('海里', QgsUnitTypes.DistanceNauticalMiles),
)


def to_wgs84(point, source_crs):
    """把画布坐标转换到 WGS84 经纬度"""
    target = QgsCoordinateReferenceSystem(WGS84)
    if source_crs is None or source_crs == target:
        return QgsPointXY(point)

    transform = QgsCoordinateTransform(source_crs, target, QgsProject.instance())
    converted = transform.transform(QgsPointXY(point))
    return QgsPointXY(converted.x(), converted.y())


def from_wgs84(point, target_crs):
    """把 WGS84 经纬度转换到目标坐标系"""
    source = QgsCoordinateReferenceSystem(WGS84)
    if target_crs is None or target_crs == source:
        return QgsPointXY(point)

    transform = QgsCoordinateTransform(source, target_crs, QgsProject.instance())
    converted = transform.transform(QgsPointXY(point))
    return QgsPointXY(converted.x(), converted.y())


# ---------------------------------------------------------------------------
# 范围圈（等距圆）
# ---------------------------------------------------------------------------
def destination_point(point, bearing_deg, distance_m, ellipsoid='WGS84'):
    """从 point 出发，沿 bearing_deg 方向走 distance_m，求终点经纬度

    用 Vincenty 正算（椭球面），这是"按给定距离和方向求目标点"的标准解法，
    比在小范围内用球面公式更准。
    """
    a = 6378137.0
    f = 1 / 298.257223563
    b = (1 - f) * a

    lat1 = math.radians(point.y())
    lon1 = math.radians(point.x())
    alpha1 = math.radians(bearing_deg)
    s = float(distance_m)

    if s == 0:
        return QgsPointXY(point)

    tan_u1 = (1 - f) * math.tan(lat1)
    cos_u1 = 1.0 / math.sqrt(1 + tan_u1 * tan_u1)
    sin_u1 = tan_u1 * cos_u1
    sigma1 = math.atan2(tan_u1, math.cos(alpha1))
    sin_alpha = cos_u1 * math.sin(alpha1)
    cos_sq_alpha = 1 - sin_alpha * sin_alpha
    u_sq = cos_sq_alpha * (a * a - b * b) / (b * b)
    A = 1 + u_sq / 16384 * (4096 + u_sq * (-768 + u_sq * (320 - 175 * u_sq)))
    B = u_sq / 1024 * (256 + u_sq * (-128 + u_sq * (74 - 47 * u_sq)))

    sigma = s / (b * A)
    for _ in range(100):
        cos_2sm = math.cos(2 * sigma1 + sigma)
        sin_sigma = math.sin(sigma)
        cos_sigma = math.cos(sigma)
        delta_sigma = (B * sin_sigma *
                       (cos_2sm + B / 4 *
                        (cos_sigma * (-1 + 2 * cos_2sm * cos_2sm)
                         - B / 6 * cos_2sm * (-3 + 4 * sin_sigma * sin_sigma)
                         * (-3 + 4 * cos_2sm * cos_2sm))))
        sigma_new = s / (b * A) + delta_sigma
        if abs(sigma_new - sigma) < 1e-12:
            sigma = sigma_new
            break
        sigma = sigma_new

    sin_sigma = math.sin(sigma)
    cos_sigma = math.cos(sigma)
    cos_2sm = math.cos(2 * sigma1 + sigma)

    tmp = sin_u1 * sin_sigma - cos_u1 * cos_sigma * math.cos(alpha1)
    lat2 = math.atan2(sin_u1 * cos_sigma + cos_u1 * sin_sigma * math.cos(alpha1),
                      (1 - f) * math.sqrt(sin_alpha * sin_alpha + tmp * tmp))
    lam = math.atan2(sin_sigma * math.sin(alpha1),
                     cos_u1 * cos_sigma - sin_u1 * sin_sigma * math.cos(alpha1))
    C = f / 16 * cos_sq_alpha * (4 + f * (4 - 3 * cos_sq_alpha))
    L = lam - (1 - C) * f * sin_alpha * (
        sigma + C * sin_sigma * (cos_2sm + C * cos_sigma *
                                 (-1 + 2 * cos_2sm * cos_2sm)))
    lon2 = lon1 + L

    return QgsPointXY(math.degrees(lon2), math.degrees(lat2))


def circle_points(center, radius_m, segments=180, ellipsoid='WGS84'):
    """生成以 center 为圆心、radius_m 为半径的等距圆（经纬度点列表）

    注意：这不是简单的"经纬度上加半径"，而是在椭球面上按固定距离
    逐方位角求点——这样每个方向上的距离都真的等于 radius_m。
    """
    segments = max(8, int(segments))
    points = []
    for i in range(segments):
        bearing = 360.0 * i / segments
        points.append(destination_point(center, bearing, radius_m, ellipsoid))
    return points


class Measurement(object):
    """一次两点测量的完整结果"""

    def __init__(self, point_a, point_b, crs_authid=WGS84, ellipsoid='WGS84'):
        self.point_a = QgsPointXY(point_a)
        self.point_b = QgsPointXY(point_b)
        self.crs_authid = crs_authid

        self.distance_m = distance_meters(self.point_a, self.point_b,
                                          crs_authid, ellipsoid)

        # 两点完全重合时，bearing() 会返回 180°，这对用户没有意义，
        # 标记为 None，界面上显示为 "—"。
        self.is_degenerate = self.distance_m == 0.0
        if self.is_degenerate:
            self.bearing_deg = None
            self.reverse_bearing_deg = None
        else:
            self.bearing_deg = initial_bearing(self.point_a, self.point_b)
            self.reverse_bearing_deg = reverse_bearing(self.point_a, self.point_b)

        # 经纬度差（度）
        self.delta_lon = self.point_b.x() - self.point_a.x()
        self.delta_lat = self.point_b.y() - self.point_a.y()

        # 大致坡度角：用距离与高差（本工具无高程，留 0）
        self.slope_deg = 0.0

    @property
    def compass(self):
        if self.bearing_deg is None:
            return '—'
        return compass_label(self.bearing_deg)

    @property
    def bearing_text(self):
        if self.bearing_deg is None:
            return '—'
        return f'{self.bearing_deg:.3f}°'

    @property
    def reverse_bearing_text(self):
        if self.reverse_bearing_deg is None:
            return '—'
        return f'{self.reverse_bearing_deg:.3f}°'

    @property
    def distance_text(self):
        return format_distance(self.distance_m)

    def summary(self):
        """多行文本汇总，用于面板显示"""
        if self.is_degenerate:
            bearing_line = '方位角：—（两点重合）\n反方位角：—'
        else:
            bearing_line = (f'方位角：{self.bearing_text}  ({self.compass})\n'
                            f'反方位角：{self.reverse_bearing_text}')
        return (
            f'A：{self.point_a.x():.6f}, {self.point_a.y():.6f}\n'
            f'B：{self.point_b.x():.6f}, {self.point_b.y():.6f}\n'
            f'\n'
            f'距离：{self.distance_text}\n'
            f'{bearing_line}\n'
            f'\n'
            f'经度差：{self.delta_lon:+.6f}°\n'
            f'纬度差：{self.delta_lat:+.6f}°'
        )


# ---------------------------------------------------------------------------
# 多点线段测量（折线）
# ---------------------------------------------------------------------------
def format_area(m2):
    """按数量级自动选择可读面积单位"""
    if m2 < 1_000_000:
        return f'{m2:.1f} 平方米'
    if m2 < 1_000_000_000_000:
        return f'{m2 / 1_000_000.0:.3f} 平方公里'
    return f'{m2 / 1_000_000_000_000.0:.3f} 万平方公里'


def polygon_area_m2(points, crs_authid=WGS84, ellipsoid='WGS84'):
    """多边形的椭球面积（平方米）

    QGIS 4 的 QgsDistanceArea.measurePolygon 直接接受点序列；QGIS 3.x 的
    签名要求多边形对象。这里两种签名都兼容，都取不到就返回 0。
    """
    points = [QgsPointXY(p) for p in points]
    if len(points) < 3:
        return 0.0
    area = make_distance_area(crs_authid, ellipsoid)
    try:
        return float(area.measurePolygon(points))
    except TypeError:
        pass
    polygon = _make_polygon(points)
    if polygon is None:
        return 0.0
    try:
        return float(area.measurePolygon(polygon))
    except Exception:
        return 0.0


def _make_polygon(points):
    """构造多边形对象（仅 QGIS 3.x 的 measurePolygon 需要）"""
    try:
        from qgis.core import QgsLineString, QgsPolygonXY
        polygon = QgsPolygonXY()
        polygon.setExteriorRing(QgsLineString(list(points) + [points[0]]))
        return polygon
    except (ImportError, AttributeError, TypeError):
        return None


def polygon_center(points):
    """多边形中心（面积质心），退化时退回顶点/外接框中心

    在传入点所在的坐标系内计算：给画布坐标就得到画布上的视觉中心，
    给经纬度就得到经纬度中心。对凸多边形落在图形内部；凹多边形的
    面积质心可能在外部，但仍是标准的几何中心。
    """
    pts = [QgsPointXY(p) for p in points]
    n = len(pts)
    if n == 0:
        return QgsPointXY()
    if n == 1:
        return QgsPointXY(pts[0])
    if n == 2:
        return QgsPointXY((pts[0].x() + pts[1].x()) / 2.0,
                          (pts[0].y() + pts[1].y()) / 2.0)

    area2 = 0.0          # 二倍有向面积
    cx_num = 0.0
    cy_num = 0.0
    for i in range(n):
        j = (i + 1) % n
        cross = pts[i].x() * pts[j].y() - pts[j].x() * pts[i].y()
        area2 += cross
        cx_num += (pts[i].x() + pts[j].x()) * cross
        cy_num += (pts[i].y() + pts[j].y()) * cross

    if abs(area2) < 1e-9:
        # 退化（共线等）：退回顶点均值
        return QgsPointXY(sum(p.x() for p in pts) / n,
                          sum(p.y() for p in pts) / n)
    return QgsPointXY(cx_num / (3.0 * area2), cy_num / (3.0 * area2))


class LineSegment(object):
    """折线中的一段（A→B）"""

    def __init__(self, point_a, point_b, crs_authid=WGS84, ellipsoid='WGS84'):
        self.point_a = QgsPointXY(point_a)
        self.point_b = QgsPointXY(point_b)
        self.distance_m = distance_meters(self.point_a, self.point_b,
                                          crs_authid, ellipsoid)

        # 重合点没有方位角意义，与两点测距保持一致：标记为 None
        self.is_degenerate = self.distance_m == 0.0
        self.bearing_deg = None if self.is_degenerate \
            else initial_bearing(self.point_a, self.point_b)

    @property
    def distance_text(self):
        return format_distance(self.distance_m)


class LineTurn(object):
    """折线中间节点处的转折角

    入射方向 = 前一段的方位角，出射方向 = 后一段的方位角；
    两者夹角归一化到 (-180, 180]，正数为右转、负数为左转。
    """

    def __init__(self, index, from_bearing_deg, to_bearing_deg):
        self.index = index
        delta = float(to_bearing_deg) - float(from_bearing_deg)
        while delta > 180.0:
            delta -= 360.0
        while delta <= -180.0:
            delta += 360.0
        self.delta_deg = delta
        self.turn_deg = abs(delta)
        if abs(delta) < 1e-9:
            self.direction = '直行'
        elif delta > 0:
            self.direction = '右转'
        else:
            self.direction = '左转'


class LineMeasurement(object):
    """多点折线测量的完整结果

    闭合（closed=True）时额外给出闭合段长度、周长与椭球面积；
    面积只在至少 3 个不共线点时有意义，否则为 0。
    """

    def __init__(self, points, closed=False, crs_authid=WGS84,
                 ellipsoid='WGS84'):
        self.points = [QgsPointXY(p) for p in points]
        self.closed = bool(closed)
        self.crs_authid = crs_authid
        self.ellipsoid = ellipsoid

        self.segments = []
        for i in range(len(self.points) - 1):
            self.segments.append(
                LineSegment(self.points[i], self.points[i + 1],
                            crs_authid, ellipsoid))

        # 转折角：每个中间节点（前后都有线段）
        self.turns = []
        for i in range(1, len(self.points) - 1):
            prev_seg = self.segments[i - 1]
            next_seg = self.segments[i]
            if prev_seg.bearing_deg is None or next_seg.bearing_deg is None:
                continue
            self.turns.append(LineTurn(i, prev_seg.bearing_deg,
                                       next_seg.bearing_deg))

        self.open_total_m = sum(seg.distance_m for seg in self.segments)

        # 闭合段（末点 → 首点）也是一条真实的边，单独保留，
        # 这样图面上每条边都能标注长度
        self.closing_segment = None
        if self.closed and len(self.points) >= 2:
            self.closing_segment = LineSegment(
                self.points[-1], self.points[0], crs_authid, ellipsoid)
        self.closing_m = (self.closing_segment.distance_m
                          if self.closing_segment is not None else 0.0)

    # ---------- 汇总量 ----------
    @property
    def point_count(self):
        return len(self.points)

    @property
    def segment_count(self):
        """边数：闭合时包含闭合段"""
        return len(self.segments) + (1 if self.closing_segment else 0)

    def all_segments(self):
        """所有边：开放段 + 闭合段（若已闭合）"""
        segs = list(self.segments)
        if self.closing_segment is not None:
            segs.append(self.closing_segment)
        return segs

    @property
    def total_m(self):
        """折线总长；闭合时等于周长（含闭合段）"""
        return self.open_total_m + self.closing_m

    @property
    def perimeter_m(self):
        return self.total_m if self.closed else 0.0

    @property
    def area_m2(self):
        """闭合成环时的椭球面积；未闭合或少于 3 点时为 0"""
        if not self.closed or len(self.points) < 3:
            return 0.0
        return polygon_area_m2(self.points, self.crs_authid, self.ellipsoid)

    @property
    def total_text(self):
        return format_distance(self.total_m)

    @property
    def area_text(self):
        return format_area(self.area_m2)

    def summary_lines(self):
        """多行文本汇总，用于结束提示（不显示方位角）"""
        if self.closed:
            lines = [f'{self.point_count} 点 / {len(self.segments)} 段',
                     f'周长 {self.total_text}']
            if self.area_m2 > 0:
                lines.append(f'面积 {self.area_text}')
        else:
            lines = [f'{self.point_count} 点 / {len(self.segments)} 段',
                     f'总长 {self.total_text}']
        if self.turns:
            lines.append('转折角 ' + '、'.join(
                f'{t.turn_deg:.1f}°{t.direction}' for t in self.turns))
        return lines


def line_measurement(points, closed=False, crs_authid=WGS84,
                     ellipsoid='WGS84'):
    """多点折线测量入口：给一串点，返回 LineMeasurement"""
    return LineMeasurement(points, closed=closed, crs_authid=crs_authid,
                           ellipsoid=ellipsoid)
