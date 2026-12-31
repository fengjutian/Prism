import {Button, Card, Modal} from "@prism/ui";
import {useEffect, useState, useRef} from "react";
import {usePreferences} from "../preferences/Preferences";
import {isTauri} from "./runtime";
type Report = {
  status: "external" | "ready" | "failed" | "occupied" | "unhealthy" | "starting" | "stopped";
  pid: number | null;
  uptime: number;
  retries: number;
};
type Action = "start" | "stop" | "restart";

async function service(action: Action | "status") {
  const {invoke} = await import("@tauri-apps/api/core");
  return invoke<Report>("desktop_service", {action});
}
export function LocalService() {
  const {t} = usePreferences();
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [diagnostic, setDiagnostic] = useState<"collecting" | "saved" | "failed">();
  const [error, setError] = useState(false);
  const [confirm, setConfirm] = useState<Action>();
  const generation = useRef(0);
  useEffect(() => {
    if (!isTauri() || busy) return;
    const id = ++generation.current;
    const refresh = () =>
      void service("status")
        .then((value) => {
          if (id === generation.current) setReport(value);
        })
        .catch(() => {
          if (id === generation.current) setError(true);
        });
    refresh();
    const timer = setInterval(refresh, 4000);
    return () => {
      generation.current++;
      clearInterval(timer);
    };
  }, [busy]);
  if (!isTauri()) return null;
  const status = {
    external: t("由外部管理"),
    ready: t("本地服务运行中"),
    failed: t("后端启动失败"),
    occupied: t("本地端口 18765 已被占用"),
    unhealthy: t("健康检查异常"),
    starting: t("后端正在启动"),
    stopped: t("服务已停止"),
  };
  const labels = {start: t("启动服务"), restart: t("重启服务"), stop: t("停止服务")};
  async function exportDiagnostics() {
    setDiagnostic("collecting");
    try {
      const {invoke} = await import("@tauri-apps/api/core");
      const report = await invoke("desktop_diagnostics");
      const {saveResultBlob} = await import("../api");
      const result = await saveResultBlob(
        new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}),
        `Prism-diagnostics-${new Date().toISOString().replaceAll(":", "-")}.json`,
      );
      setDiagnostic(result ? "saved" : undefined);
    } catch {
      setDiagnostic("failed");
    }
  }
  async function perform(action: Action | "logs") {
    setConfirm(undefined);
    setBusy(true);
    setError(false);
    try {
      if (action === "logs") {
        const {invoke} = await import("@tauri-apps/api/core");
        await invoke("open_log_folder");
      } else setReport(await service(action));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card size="small" title={t("本地后端服务")}>
      {report && (
        <p>
          {status[report.status]}
          {report.pid && (
            <>
              {" "}
              · PID {report.pid} · {t("运行 {0} 秒 · 自动重启 {1} 次", report.uptime, report.retries)}
            </>
          )}
        </p>
      )}
      {error && <p role="alert">{t("无法操作本地服务，请查看日志。")}</p>}
      <div style={{display: "flex", gap: 8, flexWrap: "wrap"}}>
        {report &&
          report.status !== "external" &&
          (report.pid ? (
            <>
              <Button disabled={busy} onClick={() => setConfirm("restart")}>
                {labels.restart}
              </Button>
              <Button disabled={busy} onClick={() => setConfirm("stop")}>
                {labels.stop}
              </Button>
            </>
          ) : (
            <Button disabled={busy || report.status === "starting"} onClick={() => void perform("start")}>
              {labels.start}
            </Button>
          ))}
        <Button disabled={busy} onClick={() => void perform("logs")}>
          {t("打开日志目录")}
        </Button>
        <Button disabled={busy || diagnostic === "collecting"} onClick={() => void exportDiagnostics()}>
          {diagnostic === "collecting" ? t("正在收集诊断信息…") : t("导出诊断报告")}
        </Button>
      </div>
      <p>
        <small>
          {t("报告仅含版本、服务状态、Office 检测结果和存储统计，不含文件路径、日志正文或凭据。")}
        </small>
      </p>
      {diagnostic === "saved" && <p role="status">{t("诊断报告已保存。")}</p>}
      {diagnostic === "failed" && <p role="alert">{t("诊断报告导出失败，请重试。")}</p>}
      {confirm && (
        <Modal
          open
          title={labels[confirm]}
          onCancel={() => setConfirm(undefined)}
          onOk={() => void perform(confirm)}
        >
          {t("操作会中断本地正在运行的任务，是否继续？")}
        </Modal>
      )}
    </Card>
  );
}
