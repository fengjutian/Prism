import {Disclosure, DisclosureSummary} from "@prism/ui";
import {useEffect, useState} from "react";
import {Button} from "@prism/ui";
import {Play, RotateCcw} from "lucide-react";
import {api, request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";

async function inspect(id: string) {
  const run = (await api.runs({conversation_id: id, limit: 1})).items[0];
  if (!run || !["cancelled", "failed"].includes(run.status)) return null;
  const [files, checks] = await Promise.all([
    request<{files: {path: string; conflict: boolean; rewound: boolean}[]}>(
      `/runs/${run.id}/file-checkpoints`,
    ),
    request<{items: {tool: string; status: string; ok?: boolean; matched?: boolean}[]}>(
      `/runs/${run.id}/preview-checks`,
    ),
  ]);
  const last = checks.items[0];
  return {
    id: run.id,
    files: files.files.map(
      (f) => `${f.path}（${f.rewound ? "已撤回" : f.conflict ? "有变更或无法读取" : "与检查点一致"}）`,
    ),
    check: last
      ? `${last.tool} · ${last.ok === false || last.matched === false ? "未通过" : last.status}`
      : "暂无验证记录",
  };
}

export function ResumeWork({
  id,
  disabled,
  send,
}: {
  id: string;
  disabled: boolean;
  send: (text: string) => Promise<boolean>;
}) {
  const {t} = usePreferences();
  const [data, setData] = useState<Awaited<ReturnType<typeof inspect>>>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    inspect(id)
      .then((value) => {
        if (active) setData(value);
      })
      .catch(() => {
        if (active) setError("无法读取运行检查点");
      });
    return () => {
      active = false;
    };
  }, [id]);
  async function resume() {
    setBusy(true);
    try {
      const latest = await inspect(id);
      const state = useChat.getState();
      if (!latest || latest.id !== data?.id || state.conversation?.id !== id || state.busy) return;
      const message = `继续完成当前会话中上次中断的任务。运行 ${latest.id}。文件检查点：${JSON.stringify(latest.files)}。最近验证：${latest.check}。保留用户修改，从未完成的步骤继续，仅核对相关文件。`;
      await send(message);
    } catch {
      setError("无法从检查点继续");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="resume-work">
      {data && (
        <>
          <Disclosure className="resume-work-details">
            <DisclosureSummary className="resume-work-summary">
              <RotateCcw aria-hidden="true" size={14} />
              {t("运行检查点")} · {data.files.length}
            </DisclosureSummary>
            <div className="resume-work-popover">
              <div className="resume-work-files">
                {data.files.map((f) => (
                  <div key={f}>{f}</div>
                ))}
              </div>
              <p>{data.check}</p>
            </div>
          </Disclosure>
          <Button
            type="primary"
            icon={<Play aria-hidden="true" size={14} />}
            loading={busy}
            disabled={disabled || busy}
            onClick={() => void resume()}
          >
            {t("从检查点继续")}
          </Button>
        </>
      )}
      {error && (
        <small className="resume-work-error" role="status">
          {t(error)}
        </small>
      )}
    </div>
  );
}
