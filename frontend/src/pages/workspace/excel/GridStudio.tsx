import {calculatePreview} from "./gridPreview";
import {GridAssistant} from "./GridAssistant";
import {GridInsights} from "./GridInsights";
import {useAuth} from "../../../stores/auth";
import {getApiBase} from "../../../client/config";
import {queryLocal, readPdf} from "./gridImport";
import {draftStore} from "./gridDraft";
import {cellDifferences, shareRows, snapshotTimer} from "./gridHistory";
import {useGridJob} from "./gridJobs";
import {useState, useEffect, useRef, lazy, Suspense} from "react";
import {Button, Select, Input, Textarea, FilePicker} from "@prism/ui";
import {api, saveResultBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {startGrid, type Engine} from "./gridEngine";
import type {Matrix} from "./gridAnalysis";
import type {IWorkbookData} from "@univerjs/presets";
import "./grid.css";

const Chart = lazy(() => import("./GridChart"));
type Snapshot = {data: IWorkbookData; id: number; time: string};
function read(range: NonNullable<ReturnType<Engine["book"]["getActiveRange"]>>) {
  const area = range.getRange();
  if ((area.endRow - area.startRow + 1) * (area.endColumn - area.startColumn + 1) > 50000) throw Error();
  return range.getValues().map((row) => row.map((v) => v ?? null));
}
export default function GridStudio({
  source,
  busy,
  agentId,
  send,
  close,
}: {
  source?: File;
  busy: boolean;
  agentId?: string;
  send: (file: File, text: string) => Promise<void>;
  close: () => void;
}) {
  const {t, language} = usePreferences();
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<Engine | null>(null);
  const userId = useAuth((s) => s.me?.key_id);
  const [sql, setSql] = useState("SELECT name FROM sqlite_master WHERE type = 'table'");
  const [auto, setAuto] = useState(false);
  const draftKey = JSON.stringify([getApiBase(), userId, source?.name ?? null]);
  const [history, save] = useState<Snapshot[]>([]);
  const [difference, setDifference] = useState<ReturnType<typeof cellDifferences>>();
  const capture = useRef<(() => void) | null>(null);
  const [restore, setRestore] = useState<Snapshot>();
  const [initial] = useState({language, t});
  const [ready, setReady] = useState(false);
  const [message, notify] = useState("");
  const [mode, choose] = useState("quality");
  const [key, setKey] = useState("1");
  const [value, setValue] = useState("2");
  const [against, setAgainst] = useState("");
  const [aggregate, setAggregate] = useState("sum");
  const [result, show] = useState<Matrix>();
  const [command, setCommand] = useState("");
  const [changes, compare] = useState<Matrix>();
  const [prompt, ask] = useState("");
  const [schedule, setSchedule] = useState("0 9 * * 1");
  const [working, setWorking] = useState(false);
  const {execute, pending, cancel} = useGridJob();
  const [panel, setPanel] = useState(true);
  const [print, preview] = useState(false);
  const [chart, visualize] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [name, rename] = useState(source?.name ?? t("新工作簿"));
  const labels: Record<string, string> = {
    quality: t("数据质量"),
    trim: t("清理首尾空格"),
    unique: t("按键去重"),
    mask: t("敏感字段脱敏"),
    fill: t("向下填充"),
    pivot: t("分类汇总"),
    anomaly: t("异常检测（2σ）"),
    forecast: t("线性预测三期"),
    correlation: t("相关分析"),
    reconcile: t("按键对账"),
    diff: t("版本差异"),
    chart: t("图表与指标"),
    trace: t("公式引用"),
    print: t("打印预览"),
  };
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof snapshotTimer> | undefined;
    const {language, t} = initial;
    async function init() {
      try {
        const data = restore
          ? structuredClone(restore.data)
          : source
            ? await execute({kind: "open", source})
            : {name: t("新工作簿")};
        if (disposed || !host.current) return;
        const instance = startGrid(host.current, language === "en", data);
        engine.current = instance;
        function snapshot() {
          if (disposed) return;
          const next = {
            id: performance.now(),
            data: instance.book.save(),
            time: new Date().toLocaleTimeString(),
          };
          save((prev) => {
            const data = shareRows(prev[0]?.data, next.data);
            return data === prev[0]?.data ? prev : [{...next, data}, ...prev.slice(0, 3)];
          });
        }
        snapshot();
        timer = snapshotTimer(snapshot);
        capture.current = timer.flush;
        instance.watch(timer.request);
        setReady(true);
      } catch {
        if (!disposed) notify(t("无法加载工作簿，请检查文件格式与大小。"));
      }
    }
    void init();
    return () => {
      disposed = true;
      cancel();
      timer?.stop();
      capture.current = null;
      engine.current?.dispose();
      engine.current = null;
    };
  }, [source, restore, initial, execute, cancel]);
  useEffect(() => {
    if (auto && history[0] && userId)
      void draftStore(draftKey, history[0].data).catch(() => {
        setAuto(false);
        notify(t("草稿保存失败"));
      });
  }, [auto, history, draftKey, userId, t]);
  function current() {
    const book = engine.current?.book;
    if (!book) throw Error();
    return book;
  }
  async function run(task: () => unknown) {
    setWorking(true);
    notify("");
    try {
      await task();
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      notify(t("操作失败，请检查选区、列号、唯一键、数值及权限。"));
    } finally {
      setWorking(false);
    }
  }
  const previewSerial = useRef(0);
  function reset() {
    previewSerial.current++;
    show(undefined);
    compare(undefined);
    preview(false);
    visualize(false);
    notify("");
  }
  async function inspect(local = false, selectedMode = mode) {
    reset();
    const book = current();
    const selected = book.getActiveRange();
    const range =
      !selected || (selected.getHeight() === 1 && selected.getWidth() === 1)
        ? book.getActiveSheet().getDataRange()
        : selected;
    const rows = read(range);
    const mode = local ? "command" : selectedMode;
    const second = mode === "diff" || mode === "reconcile" ? book.getSheetByName(against) : null;
    if ((mode === "diff" || mode === "reconcile") && !second) throw Error();
    if (mode === "trace") {
      const output: Matrix = [[t("单元格"), t("公式"), t("引用区域")]];
      range.getFormulas().forEach((row, r) => {
        row.forEach((formula, c) => {
          if (formula)
            output.push([
              book
                .getActiveSheet()
                .getRange(range.getRow() + r, range.getColumn() + c)
                .getA1Notation(),
              formula,
              formula
                .match(/(?:'[^']+'!|[\w]+!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?/gi)
                ?.join(", ") ?? "",
            ]);
        });
      });
      show(output);
      return;
    }
    if (mode === "chart" || mode === "print") {
      if (
        (mode === "chart" && rows.length > 1001) ||
        (mode === "print" && rows.length * rows[0].length > 5000)
      )
        throw Error();
      show(rows);
      visualize(mode === "chart");
      preview(mode === "print");
      return;
    }
    const other = second ? read(second.getDataRange()) : [];
    const serial = previewSerial.current;
    const job = {
      kind: "analysis" as const,
      language,
      mode,
      rows,
      other,
      key: Number(key) - 1,
      value: Number(value) - 1,
      aggregate,
      command: local ? command : undefined,
    };
    const size = rows.length * (rows[0]?.length ?? 0) + other.length * (other[0]?.length ?? 0);
    const {output, diff} = size >= 2000 ? await execute(job) : calculatePreview(job);
    if (serial !== previewSerial.current) return;
    show(output);
    compare(diff);
  }
  function apply(rows: Matrix) {
    const book = current();
    const sheet = book.create(
      t("结果_{0}", Date.now().toString().slice(-8)),
      Math.max(rows.length, 100),
      Math.max(26, rows[0].length),
    );
    try {
      sheet
        .getRange(0, 0, rows.length, rows[0].length)
        .setValues(
          rows.map((row) =>
            row.map((v) => ({v, t: typeof v === "string" ? 1 : typeof v === "boolean" ? 3 : 2})),
          ),
        );
      book.setActiveSheet(sheet);
      reset();
    } catch (e) {
      book.deleteSheet(sheet);
      throw e;
    }
  }
  async function file() {
    if (!name.trim() || /[\\/:*?"<>|]/.test(name)) throw Error();
    return execute({kind: "export", data: {...current().save(), name}});
  }
  const requests = [
    t("根据需求生成公式，给出引用和预期结果。"),
    t("检查公式错误，列出修复前后差异。"),
    t("分析变化原因，区分证据和假设。"),
    t("按现有样本推断填充规则，标明不确定项。"),
    t("从已授权的只读 SQL 数据源导入查询结果。"),
    t("协调数据、财务、Word 和 PPT 专家，核对口径并生成分析报告和演示稿。"),
  ];
  return (
    <section className="grid-studio">
      <div className="xs-actions">
        <Button onClick={() => setConfirm(true)}>{t("返回工作台")}</Button>
        {pending && (
          <>
            <span role="status">{t("处理中")}</span>
            <Button
              onClick={() => {
                cancel();
                if (!ready) close();
              }}
            >
              {t("取消")}
            </Button>
          </>
        )}
        <Input style={{width: 180}} value={name} onChange={(e) => rename(e.target.value)} />
        <Button
          disabled={!ready || working}
          onClick={() =>
            void run(async () => {
              const copy = await file();
              await saveResultBlob(copy, copy.name);
            })
          }
        >
          {t("下载工作簿副本")}
        </Button>
        <Button onClick={() => setPanel(!panel)}>{t("分析与自动化")}</Button>
        {confirm && (
          <>
            <span>{t("离开将清除本次编辑和快照。")}</span>
            <Button
              disabled={working}
              onClick={() => {
                if (!auto || !ready) {
                  close();
                  return;
                }
                void run(async () => {
                  await draftStore(draftKey, current().save());
                  close();
                });
              }}
            >
              {t("确认离开")}
            </Button>
            <Button onClick={() => setConfirm(false)}>{t("取消")}</Button>
          </>
        )}
      </div>
      <small>{t("请下载副本保存。复杂样式、图表及验证规则可能丢失，隐藏表也会导入。")}</small>
      {message && <strong role="status">{message}</strong>}
      <div className="grid-body">
        <div className="grid-host" ref={host} />
        {ready && (
          <aside style={panel ? undefined : {display: "none"}}>
            {engine.current && (
              <GridInsights engine={engine.current} revision={history[0]?.id} apply={apply} />
            )}
            <GridAssistant current={current} agentId={agentId} />
            <strong>{t("分析与自动化")}</strong>
            <Input
              value={command}
              placeholder={t("例如：按第 1 列去重、脱敏或向下填充")}
              onChange={(e) => {
                reset();
                setCommand(e.target.value);
              }}
            />
            <Button disabled={working || !command.trim()} onClick={() => void run(() => inspect(true))}>
              {t("预览本地指令")}
            </Button>
            {changes && (
              <>
                <small>{t("位置差异 {0} 处（展示前 20 处）", changes.length - 1)}</small>
                <pre>
                  {changes
                    .slice(0, 21)
                    .map((row) => row.join("\t"))
                    .join("\n")}
                </pre>
              </>
            )}
            <small>{t("选区首行为表头，单选一个单元格时使用全表。最多 5 万格。")}</small>
            <Select
              value={mode}
              onChange={(v) => {
                choose(v);
                reset();
              }}
              options={Object.entries(labels).map(([value, label]) => ({value, label}))}
            />
            <div className="xs-actions">
              {t("键列")}
              <Input
                style={{width: 56}}
                value={key}
                onChange={(e) => {
                  setKey(e.target.value);
                  reset();
                }}
              />
              {t("值列")}
              <Input
                style={{width: 56}}
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  reset();
                }}
              />
            </div>
            {mode === "pivot" && (
              <Select
                value={aggregate}
                onChange={(v) => {
                  setAggregate(v);
                  reset();
                }}
                options={[
                  {value: "sum", label: t("求和")},
                  {value: "avg", label: t("平均值")},
                  {value: "count", label: t("计数")},
                ]}
              />
            )}
            {(mode === "diff" || mode === "reconcile") && (
              <Input
                value={against}
                placeholder={t("对照工作表名称（使用全表）")}
                onChange={(e) => {
                  setAgainst(e.target.value);
                  reset();
                }}
              />
            )}
            <Button disabled={working} onClick={() => void run(inspect)}>
              {t("预览结果")}
            </Button>
            {result && (
              <>
                {chart && (
                  <Suspense fallback={null}>
                    <Chart rows={result} />
                  </Suspense>
                )}
                <small>{t("共 {0} 行，预览前 20 行", result.length)}</small>
                <pre className={print ? "grid-paper" : ""}>
                  {result
                    .slice(0, print ? result.length : 20)
                    .map((row) => row.join("\t"))
                    .join("\n")}
                </pre>
                {print ? (
                  <Button onClick={() => window.print()}>{t("打印")}</Button>
                ) : (
                  <Button onClick={() => void run(() => apply(result))}>{t("确认写入新表（仅值）")}</Button>
                )}
              </>
            )}
            <FilePicker
              multiple
              accept=".xlsx"
              disabled={working}
              onFiles={(files) =>
                void run(async () => {
                  reset();
                  show(await execute({kind: "merge", files}));
                })
              }
            >
              {t("合并同表头工作簿（首表，最多 20 份）")}
            </FilePicker>
            <FilePicker
              disabled={working}
              accept=".pdf"
              onFiles={(files) =>
                void run(async () => {
                  reset();
                  show(await readPdf(files[0]));
                })
              }
            >
              {t("本地提取 PDF 文本（请核对列）")}
            </FilePicker>
            <Textarea value={sql} onChange={(e) => setSql(e.target.value)} rows={3} />
            <FilePicker
              disabled={working}
              accept=".sqlite,.db,.sqlite3"
              onFiles={(files) =>
                void run(async () => {
                  reset();
                  show(await queryLocal(files[0], sql));
                })
              }
            >
              {t("选择 SQLite 文件并只读查询")}
            </FilePicker>
            {userId && (
              <div className="xs-actions">
                <Button
                  disabled={working}
                  onClick={() =>
                    void run(async () => {
                      if (auto) {
                        setAuto(false);
                        await draftStore(draftKey, null);
                      } else {
                        capture.current?.();
                        setAuto(true);
                      }
                    })
                  }
                >
                  {auto ? t("关闭自动保存并删除草稿") : t("开启本机自动保存（覆盖同名草稿）")}
                </Button>
                <Button
                  disabled={working || auto}
                  onClick={() =>
                    void run(async () => {
                      const data = await draftStore(draftKey);
                      if (!data) {
                        notify(t("未找到同名草稿"));
                        return;
                      }
                      reset();
                      setReady(false);
                      setRestore({data, id: performance.now(), time: new Date().toLocaleTimeString()});
                    })
                  }
                >
                  {t("恢复同名草稿")}
                </Button>
              </div>
            )}
            <strong>{t("会话快照（最多 4 份）")}</strong>
            <div className="xs-actions">
              {history.map((item) => (
                <div key={item.id} className="xs-actions">
                  <Button
                    disabled={working}
                    onClick={() => {
                      reset();
                      setDifference(undefined);
                      capture.current?.();
                      setReady(false);
                      setRestore({...item});
                    }}
                  >
                    {item.time}
                  </Button>
                  <Button
                    disabled={working}
                    onClick={() => setDifference(cellDifferences(item.data, current().save()))}
                  >
                    {t("版本差异")}
                  </Button>
                </div>
              ))}
            </div>
            {difference && (
              <>
                <small>{t("位置差异 {0} 处（展示前 20 处）", difference.count)}</small>
                <pre>{difference.lines.join("\n")}</pre>
              </>
            )}
            <strong>{t("Excel 专家")}</strong>
            <Select
              placeholder={t("选择专家任务")}
              onChange={ask}
              options={requests.map((label) => ({label, value: label}))}
            />
            <Textarea rows={4} value={prompt} onChange={(e) => ask(e.target.value)} />
            <Button
              disabled={busy || working || !prompt.trim()}
              onClick={() =>
                void run(async () =>
                  send(await file(), `${prompt}\n${t("先提供变更预览，等我确认后再生成副本。")}`),
                )
              }
            >
              {t("附上完整副本并发送")}
            </Button>
            <FilePicker
              accept=".pdf,.png,.jpg,.jpeg"
              onFiles={(files) => {
                const input = files[0];
                if (input && !busy)
                  void run(() => send(input, t("提取附件表格，标明识别不确定项，生成 Excel 副本。")));
              }}
            >
              {t("选择 PDF 或图片并发送识别")}
            </FilePicker>
            <small>{t("发送后将离开编辑器，请先保存。专家能力取决于模型和工具授权。")}</small>
            <strong>{t("定时报告")}</strong>
            <small>{t("仅使用上方指令，不附带工作簿。请指定可访问的数据源。")}</small>
            <Input value={schedule} onChange={(e) => setSchedule(e.target.value)} />
            <Button
              disabled={!agentId || working || !prompt.trim()}
              onClick={() =>
                void run(async () => {
                  if (!agentId) return;
                  await api.createCronJob(agentId, {name, prompt, schedule});
                  notify(t("定时任务已创建"));
                })
              }
            >
              {t("创建定时任务")}
            </Button>
          </aside>
        )}
      </div>
    </section>
  );
}
