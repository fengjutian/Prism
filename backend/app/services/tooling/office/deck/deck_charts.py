"""Editable PowerPoint charts, including a stacked-column bridge and a mixed plot."""

import math
from itertools import accumulate

from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_TICK_LABEL_POSITION
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

KINDS = {
    "area": XL_CHART_TYPE.AREA,
    "stacked": XL_CHART_TYPE.COLUMN_STACKED,
    "radar": XL_CHART_TYPE.RADAR_MARKERS,
    "doughnut": XL_CHART_TYPE.DOUGHNUT,
    "scatter": XL_CHART_TYPE.XY_SCATTER,
    "bubble": XL_CHART_TYPE.BUBBLE,
    "combo": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "waterfall": XL_CHART_TYPE.COLUMN_STACKED,
}


def chart_data(kind, categories, series):
    count = len(categories)
    if not series or any(len(s["values"]) != count or not all(map(math.isfinite, s["values"])) for s in series):
        raise ValueError
    if kind in ("scatter", "bubble"):
        data = BubbleChartData() if kind == "bubble" else XyChartData()
        for group in series:
            target = data.add_series(group["name"])
            sizes = group.get("sizes", [])
            if kind == "bubble" and (len(sizes) != count or any(not math.isfinite(v) or v <= 0 for v in sizes)):
                raise ValueError
            for i, (x, y) in enumerate(zip(categories, group["values"], strict=True)):
                if not math.isfinite(float(x)):
                    raise ValueError
                if kind == "bubble":
                    target.add_data_point(float(x), y, sizes[i])
                else:
                    target.add_data_point(float(x), y)
        return data
    if kind == "radar" and count < 3 or kind == "combo" and len(series) < 2:
        raise ValueError
    data = CategoryChartData()
    values = series[0]["values"]
    if kind == "waterfall":
        # Opening balance followed by signed changes. Split at zero because
        # PowerPoint stacks negative values separately from positive ones.
        if len(series) != 1:
            raise ValueError
        totals = list(accumulate(values))
        if not all(map(math.isfinite, totals)):
            raise ValueError
        spans = [(0, totals[0]), *zip(totals[:-1], totals[1:], strict=True), (0, totals[-1])]
        data.categories = [*categories, series[0]["name"]]
        data.add_series("Base", [max(0, min(a, b)) + min(0, max(a, b)) for a, b in spans])
        for direction in ("balance", "increase", "decrease"):
            for positive in (True, False):
                parts = []
                for i, (a, b) in enumerate(spans):
                    role = "balance" if i in (0, len(spans) - 1) else "increase" if b >= a else "decrease"
                    segment = abs(max(0, b) - max(0, a)) if positive else -abs(min(0, b) - min(0, a))
                    parts.append(segment if role == direction else 0)
                data.add_series(direction + ("+" if positive else "-"), parts)
        return data
    if kind in ("pie", "doughnut") and (len(series) != 1 or count > 8 or min(values) < 0 or not any(values)):
        raise ValueError
    data.categories = categories
    for group in series:
        data.add_series(group["name"], group["values"])
    return data


def render_chart(chart, kind, accent, ink):
    if kind not in ("pie", "doughnut"):
        grid = chart.value_axis.major_gridlines.format.line
        grid.color.rgb = ink
        grid.width = Pt(0.7)
        opacity = OxmlElement("a:alpha")
        opacity.set("val", "18000")
        grid._get_or_add_ln().find(qn("a:solidFill"))[0].append(opacity)
    if kind == "waterfall":
        chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        chart.has_legend = False
        chart.plots[0].overlap = 100
        chart.plots[0].gap_width = 42
        for s, color in zip(
            chart.series,
            [None, ink, ink, accent, accent, RGBColor.from_string("CC533C"), RGBColor.from_string("CC533C")],
            strict=True,
        ):
            s.format.line.fill.background()
            inverted = s._ser.find(qn("c:invertIfNegative"))
            if inverted is None:
                inverted = OxmlElement("c:invertIfNegative")
                s._ser.find(qn("c:spPr")).addnext(inverted)
            inverted.set("val", "0")
            if color is None:
                s.format.fill.background()
            else:
                s.format.fill.solid()
                s.format.fill.fore_color.rgb = color
        return
    if kind == "combo":
        # Move the final series, keeping workbook formulas, index and both axis IDs.
        area = chart._chartSpace.chart.plotArea
        bars = area.find(qn("c:barChart"))
        line = OxmlElement("c:lineChart")
        group = OxmlElement("c:grouping")
        group.set("val", "standard")
        line.append(group)
        series = bars.findall(qn("c:ser"))[-1]
        for tag in ("c:invertIfNegative", "c:shape"):
            for item in series.findall(qn(tag)):
                series.remove(item)
        line.append(series)
        for axis in bars.findall(qn("c:axId")):
            node = OxmlElement("c:axId")
            node.set("val", axis.get("val"))
            line.append(node)
        bars.addnext(line)
        chart.series[-1].format.line.color.rgb = ink
    if kind not in ("pie", "doughnut", "bubble", "scatter"):
        for i, series in enumerate(chart.series):
            if kind in ("line", "radar") or (kind == "combo" and i == len(chart.series) - 1):
                if i < 2:
                    series.format.line.color.rgb = accent if not i else ink
            elif i < 2:
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = accent if not i else ink
            if kind == "area":
                color = (
                    accent,
                    ink,
                    RGBColor.from_string("D97732"),
                    RGBColor.from_string("7F58BC"),
                    RGBColor.from_string("63803F"),
                )[i % 5]
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = color
                opacity = OxmlElement("a:alpha")
                opacity.set("val", "42000")
                series._ser.find(qn("c:spPr")).find(qn("a:solidFill"))[0].append(opacity)
                series.format.line.color.rgb = color
                series.format.line.width = Pt(2)
