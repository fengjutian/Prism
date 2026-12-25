import {Disclosure, DisclosureSummary} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {confirmDialog, Button, Spin} from "@prism/ui";

type Preview = {
  can_rewind: boolean;
  reason?: string;
  files: {path: string; diff: string; conflict: boolean; reason?: string; rewound: boolean}[];
};

export function FileCheckpoints({runId, status}: {runId: string; status: string}) {
  const {t} = usePreferences();
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const path = `/runs/${runId}/file-checkpoints`;
  // biome-ignore lint/correctness/useExhaustiveDependencies: status 变化（运行推进/结束）时需重新拉取
  useEffect(() => {
    let active = true;
    setLoading(true);
    request<Preview>(path)
      .then((value) => {
        if (active) setPreview(value);
      })
      .catch((error) => {
        if (active) setError(String(error));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [path, status]);
  async function rewind() {
    if (!(await confirmDialog({title: t("确认恢复此运行改动的文件？")}))) return;
    setBusy(true);
    setError("");
    try {
      await request(`${path}/rewind`, {method: "POST"});
    } catch (error) {
      setError(String(error));
    }
    try {
      setPreview(await request<Preview>(path));
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  if (loading) {
    return (
      <section>
        <h3>{t("文件检查点")}</h3>
        <p role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </p>
      </section>
    );
  }
  if (!preview?.files.length && !error) return null;
  return (
    <section>
      <h3>{t("文件检查点")}</h3>
      {error && <p role="alert">{error}</p>}
      {preview?.files.map((file) => (
        <Disclosure key={file.path}>
          <DisclosureSummary>
            {file.path} {file.rewound ? t("已回退") : file.conflict ? t("有冲突") : ""}
          </DisclosureSummary>
          {file.conflict && !file.rewound && <p>{file.reason || t("文件内容已变化")}</p>}
          <pre style={{overflow: "auto", maxHeight: 320}}>{file.diff}</pre>
        </Disclosure>
      ))}
      {preview?.reason && <p>{preview.reason}</p>}
      {preview && (
        <Button disabled={!preview.can_rewind || busy} loading={busy} onClick={() => void rewind()}>
          {t("回退文件")}
        </Button>
      )}
    </section>
  );
}
