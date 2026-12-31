import {useMemo, useEffect, useRef, useState} from "react";
import {Button, Select, Input} from "@prism/ui";
import {init, type ECharts} from "echarts";
import {saveResultBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Matrix} from "./gridAnalysis";

export default function GridChart({rows}: {rows: Matrix}) {
  const {t} = usePreferences();
  const node = useRef<HTMLDivElement>(null);
  const plot = useRef<ECharts | null>(null);
  const [kind, setKind] = useState("bar");
  const [filter, setFilter] = useState("");
  const [error, setError] = useState(false);
  const data = useMemo(
    () =>
      rows
        .slice(1)
        .filter(
          (row) => String(row[0]).includes(filter) && row[1] != null && Number.isFinite(Number(row[1])),
        ),
    [rows, filter],
  );
  const total = data.reduce((n, row) => n + Number(row[1]), 0);
  useEffect(() => {
    if (!node.current) return;
    const chart = init(node.current, undefined, {devicePixelRatio: 2});
    plot.current = chart;
    const labels = data.map((row) => String(row[0]));
    const y = data.map((row) => Number(row[1]));
    const plain = ["pie", "funnel", "radar"].includes(kind);
    let running = 0;
    const offset = y.map((value) => {
      const start = running;
      running += value;
      return Math.min(start, running);
    });
    const series =
      kind === "radar"
        ? [{type: "radar", data: [{value: y}]}]
        : plain
          ? [{type: kind, data: y.map((value, i) => ({value, name: labels[i]}))}]
          : kind === "waterfall"
            ? [
                {type: "bar", stack: "s", silent: true, itemStyle: {color: "transparent"}, data: offset},
                {
                  type: "bar",
                  stack: "s",
                  data: y.map((v) => ({
                    value: Math.abs(v),
                    itemStyle: {color: v < 0 ? "#d97757" : "#098579"},
                  })),
                },
              ]
            : kind === "combo"
              ? [
                  {type: "bar", data: y},
                  {type: "line", data: y.map((_, i) => data[i][2] ?? null)},
                ]
              : [
                  {
                    type: kind === "area" ? "line" : kind,
                    areaStyle: kind === "area" ? {} : undefined,
                    data: kind === "scatter" ? data.map((row) => [Number(row[0]), Number(row[1])]) : y,
                  },
                ];
    if (data.length)
      chart.setOption({
        backgroundColor: "#fff",
        color: ["#098579", "#dd8b37", "#537cb7", "#9782c1"],
        title: {text: String(rows[0][1] ?? ""), left: "center", textStyle: {fontSize: 14}},
        tooltip: {renderMode: "richText"},
        grid: {containLabel: true, left: 10, right: 15, bottom: 12},
        radar: kind === "radar" ? {indicator: labels.map((name) => ({name})), radius: "55%"} : undefined,
        xAxis: plain ? undefined : kind === "scatter" ? {type: "value"} : {type: "category", data: labels},
        yAxis: plain ? undefined : {type: "value"},
        series,
      });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(node.current);
    return () => {
      observer.disconnect();
      chart.dispose();
      plot.current = null;
    };
  }, [kind, rows, data]);
  async function download(type: string) {
    try {
      const url = plot.current?.getDataURL({type: "png", pixelRatio: 2});
      if (!url) return;
      let blob = await (await fetch(url)).blob();
      const summary = t("共 {0} 行 · 合计 {1}", data.length, total.toLocaleString());
      if (type === "docx") {
        const {wordSummary} = await import("./gridReport");
        blob = wordSummary(new Uint8Array(await blob.arrayBuffer()), String(rows[0][1] ?? ""), summary, [
          rows[0],
          ...data,
        ]);
      }
      if (type === "pdf") {
        const {PDFDocument} = await import("pdf-lib");
        const doc = await PDFDocument.create();
        const image = await doc.embedPng(await blob.arrayBuffer());
        doc
          .addPage([image.width / 2, image.height / 2])
          .drawImage(image, {width: image.width / 2, height: image.height / 2});
        blob = new Blob([new Uint8Array(await doc.save())], {type: "application/pdf"});
      }
      if (type === "pptx") {
        const {default: Pptx} = await import("pptxgenjs");
        const deck = new Pptx();
        const slide = deck.addSlide();
        slide.addImage({data: url, x: 0.35, y: 0.3, w: 5.2, h: 5});
        slide.addText(summary, {x: 5.8, y: 1.5, w: 4, h: 2, fontSize: 20, color: "098579"});
        blob = (await deck.write({outputType: "blob"})) as Blob;
      }
      await saveResultBlob(blob, `Excel.${type}`);
    } catch {
      setError(true);
    }
  }
  return (
    <>
      <Select
        value={kind}
        onChange={setKind}
        options={Object.entries({
          bar: t("柱状图"),
          line: t("折线图"),
          pie: t("饼图"),
          area: t("面积图"),
          scatter: t("散点图"),
          waterfall: t("瀑布图"),
          funnel: t("漏斗图"),
          radar: t("雷达图"),
          combo: t("组合图（前三列）"),
        }).map(([value, label]) => ({value, label}))}
      />
      <Input placeholder={t("按首列筛选")} value={filter} onChange={(e) => setFilter(e.target.value)} />
      <strong>{t("共 {0} 行 · 合计 {1}", data.length, total.toLocaleString())}</strong>
      <div ref={node} style={{height: 280, width: "100%"}} />
      <div className="xs-actions">
        {["png", "pdf", "pptx", "docx"].map((type) => (
          <Button key={type} disabled={!data.length} onClick={() => void download(type)}>
            {type.toUpperCase()}
          </Button>
        ))}
      </div>
      {error && t("图表导出失败")}
    </>
  );
}
