/**
 * chart_card 的插件界面：柱状图 / 折线图 / 饼图，零依赖 SVG。
 *
 * 约束（plugin-protocol.md §3.8）：单文件 ESM、React 由宿主提供、样式内联。
 * 这里刻意用 `React.createElement` 而不是 `host.jsx`——`jsx(type, props, key)`
 * 的第三个参数是 key 不是 children，写错了会静默丢内容（weather_card 踩过）。
 */
export default function setup(host) {
  const h = host.React.createElement;
  const COLORS = ["#4f7cff", "#22c55e", "#f59e0b", "#ef4444", "#8b5cf6", "#06b6d4"];
  const WIDTH = 680;
  const HEIGHT = 300;
  const PAD = {left: 52, right: 16, top: 18, bottom: 56};

  function formatNumber(value) {
    if (!Number.isFinite(value)) return "-";
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  function truncate(text, max) {
    const value = String(text);
    return value.length > max ? value.slice(0, max - 1) + "…" : value;
  }

  function emptyState(message) {
    return h(
      "div",
      {style: {padding: "24px", fontSize: 13, opacity: 0.65}},
      message
    );
  }

  function arcPath(cx, cy, r, start, end) {
    const large = end - start > Math.PI ? 1 : 0;
    const x1 = cx + r * Math.cos(start);
    const y1 = cy + r * Math.sin(start);
    const x2 = cx + r * Math.cos(end);
    const y2 = cy + r * Math.sin(end);
    return `M ${cx} ${cy} L ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2} Z`;
  }

  function ChartCard({result}) {
    const data = (result && result.data) || {};
    const labels = Array.isArray(data.labels) ? data.labels.map(String) : [];
    const series = Array.isArray(data.series) ? data.series : [];
    const kind = data.kind === "line" || data.kind === "pie" ? data.kind : "bar";
    const title = data.title ? String(data.title) : "";
    const showValues = data.show_values !== false;

    if (!labels.length || !series.length) {
      return emptyState("没有可绘制的数据");
    }

    const left = PAD.left;
    const top = PAD.top;
    const plotW = WIDTH - PAD.left - PAD.right;
    const plotH = HEIGHT - PAD.top - PAD.bottom;

    const allValues = series.reduce(
      (acc, item) => acc.concat(item.values.map(Number)),
      []
    );
    const maxValue = Math.max(0, ...allValues);
    const minValue = Math.min(0, ...allValues);
    const span = maxValue - minValue || 1;
    const yOf = (value) =>
      top + plotH - ((Number(value) - minValue) / span) * plotH;

    const parts = [];

    if (kind !== "pie") {
      const grid = [0, 0.25, 0.5, 0.75, 1].map((t) => minValue + span * t);
      grid.forEach((value, index) => {
        const y = yOf(value);
        parts.push(
          h("line", {
            key: `grid-${index}`,
            x1: left,
            y1: y,
            x2: left + plotW,
            y2: y,
            stroke: "currentColor",
            strokeOpacity: 0.12,
          })
        );
        parts.push(
          h(
            "text",
            {
              key: `axis-${index}`,
              x: left - 8,
              y: y + 4,
              textAnchor: "end",
              fontSize: 10,
              fill: "currentColor",
              fillOpacity: 0.65,
            },
            formatNumber(value)
          )
        );
      });
    }

    if (kind === "bar") {
      const groupW = plotW / labels.length;
      const barW = Math.max(2, Math.min(36, (groupW * 0.72) / series.length));
      const zeroY = yOf(0);
      series.forEach((item, si) => {
        item.values.forEach((raw, i) => {
          const value = Number(raw);
          const y = yOf(value);
          const barX = left + groupW * i + groupW * 0.14 + si * barW;
          const barTop = Math.min(y, zeroY);
          const height = Math.max(0, Math.abs(y - zeroY));
          parts.push(
            h("rect", {
              key: `bar-${si}-${i}`,
              x: barX,
              y: barTop,
              width: Math.max(1, barW - 2),
              height,
              rx: 2,
              fill: COLORS[si % COLORS.length],
            })
          );
          if (showValues && series.length === 1) {
            parts.push(
              h(
                "text",
                {
                  key: `value-${si}-${i}`,
                  x: barX + (barW - 2) / 2,
                  y: barTop - 5,
                  textAnchor: "middle",
                  fontSize: 10,
                  fill: "currentColor",
                  fillOpacity: 0.75,
                },
                formatNumber(value)
              )
            );
          }
        });
      });
    } else if (kind === "line") {
      const step = labels.length === 1 ? 0 : plotW / (labels.length - 1);
      const xOf = (i) =>
        labels.length === 1 ? left + plotW / 2 : left + i * step;
      series.forEach((item, si) => {
        const color = COLORS[si % COLORS.length];
        const points = item.values
          .map((value, i) => `${xOf(i)},${yOf(value)}`)
          .join(" ");
        parts.push(
          h("polyline", {
            key: `line-${si}`,
            points,
            fill: "none",
            stroke: color,
            strokeWidth: 2,
            strokeLinejoin: "round",
          })
        );
        item.values.forEach((value, i) => {
          parts.push(
            h("circle", {
              key: `point-${si}-${i}`,
              cx: xOf(i),
              cy: yOf(value),
              r: 3,
              fill: color,
            })
          );
          if (showValues && series.length === 1) {
            parts.push(
              h(
                "text",
                {
                  key: `value-${si}-${i}`,
                  x: xOf(i),
                  y: yOf(value) - 8,
                  textAnchor: "middle",
                  fontSize: 10,
                  fill: "currentColor",
                  fillOpacity: 0.75,
                },
                formatNumber(Number(value))
              )
            );
          }
        });
      });
    } else {
      const values = series[0].values.map((value) => Math.abs(Number(value)));
      const total = values.reduce((sum, value) => sum + value, 0);
      if (!total) {
        return emptyState("饼图需要至少一个非零值");
      }
      const cx = left + plotW / 2;
      const cy = top + plotH / 2;
      const radius = Math.max(10, Math.min(plotW, plotH) / 2 - 12);
      let angle = -Math.PI / 2;
      values.forEach((value, i) => {
        const portion = value / total;
        const end = angle + portion * Math.PI * 2;
        const color = COLORS[i % COLORS.length];
        if (portion >= 0.999) {
          parts.push(
            h("circle", {key: `slice-${i}`, cx, cy, r: radius, fill: color})
          );
        } else {
          parts.push(
            h("path", {
              key: `slice-${i}`,
              d: arcPath(cx, cy, radius, angle, end),
              fill: color,
              stroke: "var(--oaos-surface, #fafafa)",
              strokeWidth: 1,
            })
          );
        }
        if (showValues && portion >= 0.08) {
          const middle = angle + (end - angle) / 2;
          parts.push(
            h(
              "text",
              {
                key: `percent-${i}`,
                x: cx + Math.cos(middle) * radius * 0.65,
                y: cy + Math.sin(middle) * radius * 0.65 + 4,
                textAnchor: "middle",
                fontSize: 11,
                fill: "#fff",
                fontWeight: 600,
              },
              `${Math.round(portion * 100)}%`
            )
          );
        }
        angle = end;
      });
    }

    if (kind !== "pie") {
      const groupW = plotW / labels.length;
      const lineStep = labels.length === 1 ? 0 : plotW / (labels.length - 1);
      labels.forEach((label, i) => {
        const x =
          kind === "line"
            ? labels.length === 1
              ? left + plotW / 2
              : left + i * lineStep
            : left + groupW * (i + 0.5);
        parts.push(
          h(
            "text",
            {
              key: `label-${i}`,
              x,
              y: top + plotH + 18,
              textAnchor: "middle",
              fontSize: 10,
              fill: "currentColor",
              fillOpacity: 0.7,
            },
            truncate(label, 8)
          )
        );
      });
    }

    const legendItems =
      kind === "pie"
        ? labels.map((label, i) => ({name: truncate(label, 12), color: COLORS[i % COLORS.length]}))
        : series.map((item, i) => ({name: item.name, color: COLORS[i % COLORS.length]}));

    return h(
      "div",
      {
        style: {
          border: "1px solid var(--oaos-border, #e5e7eb)",
          borderRadius: 12,
          padding: "12px 14px",
          background: "var(--oaos-surface, #fafafa)",
          color: "var(--oaos-text, #111827)",
        },
      },
      title
        ? h("div", {style: {fontSize: 14, fontWeight: 600, marginBottom: 6}}, title)
        : null,
      h(
        "svg",
        {
          viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
          width: "100%",
          height: "auto",
          role: "img",
          "aria-label": title || "图表",
        },
        parts
      ),
      h(
        "div",
        {
          style: {
            display: "flex",
            flexWrap: "wrap",
            gap: "12px",
            marginTop: 6,
            fontSize: 12,
            opacity: 0.8,
          },
        },
        legendItems.map((item, i) =>
          h(
            "span",
            {key: `legend-${i}`, style: {display: "inline-flex", alignItems: "center", gap: 6}},
            h("span", {
              style: {
                width: 10,
                height: 10,
                borderRadius: 2,
                background: item.color,
                display: "inline-block",
              },
            }),
            item.name
          )
        )
      )
    );
  }

  host.registerRenderer("chart_card", ChartCard);
}
