/**
 * weather_card 的插件界面。
 *
 * 约束（见 docs/features/tools/plugin-protocol.md §3.8）：
 * - **单文件 ESM**：模块由宿主取回后以 blob 形式 import，相对 import 没有基址；
 * - React 由宿主提供：`host.React` / `host.jsx`（也有 window.__OAOS_REACT__ 兜底）；
 * - 只能在 `setup(host)` 里通过 `host.registerRenderer(name, Component)` 注册渲染器，
 *   渲染器名要和清单里的 `ui` 或工具返回的 renderer 对得上。
 */
export default function setup(host) {
  const React = host.React;
  const jsx = host.jsx;

  function WeatherCard({result}) {
    const data = (result && result.data) || {};
    const unit = data.unit || "°C";
    const styles = {
      card: {
        display: "flex",
        alignItems: "center",
        gap: "18px",
        padding: "14px 18px",
        borderRadius: "12px",
        border: "1px solid var(--oaos-border, #e5e7eb)",
        background: "var(--oaos-surface, #fafafa)",
      },
      city: {fontSize: "15px", fontWeight: 600},
      summary: {fontSize: "12px", opacity: 0.7},
      range: {fontSize: "28px", fontWeight: 700, lineHeight: 1},
      low: {fontSize: "13px", opacity: 0.65},
    };

    const label = data.city ? String(data.city) : "未知城市";
    const high = data.high === undefined ? "-" : data.high;
    const low = data.low === undefined ? "-" : data.low;

    return jsx("div", {
      style: styles.card,
      children: [
        jsx("div", {style: {fontSize: "30px"}, children: "🌤️"}),
        jsx("div", {
          style: {display: "grid", gap: "2px"},
          children: [
            jsx("div", {style: styles.city, children: label}),
            jsx("div", {style: styles.summary, children: data.summary || ""}),
          ],
        }),
        jsx("div", {
          style: {marginLeft: "auto", textAlign: "right"},
          children: [
            jsx("div", {style: styles.range, children: `${high}${unit}`}),
            jsx("div", {style: styles.low, children: `最低 ${low}${unit}`}),
          ],
        }),
      ],
    });
  }

  host.registerRenderer("weather_card", WeatherCard);
}
