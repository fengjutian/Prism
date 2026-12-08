import {useEffect, useState} from "react";
import {api, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Drawer, Modal, Space, Spin} from "../../../shared/ui/kit";
import {useUi} from "../../../stores/ui";
import type {Artifact, ArtifactPreview, Page} from "../../../types";

const pageSize = 20;

export function ChatArtifacts({
  conversationId,
  busy,
  onReference,
}: {
  conversationId: string;
  busy: boolean;
  onReference: (artifact: Artifact) => void;
}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<Artifact> | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [preview, setPreview] = useState<ArtifactPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: retry/busy 是重新拉取列表的信号
  useEffect(() => {
    if (!open) return;
    let active = true;
    setPage(null);
    setFailed(false);
    void api
      .artifacts({conversation_id: conversationId, limit: pageSize, offset})
      .then((result) => {
        if (active) setPage(result);
      })
      .catch((error) => {
        if (!active) return;
        setFailed(true);
        useUi.getState().handle(error);
      });
    return () => {
      active = false;
    };
  }, [conversationId, open, offset, retry, busy]);

  async function openPreview(item: Artifact) {
    setPreviewing(true);
    try {
      setPreview(await api.artifactPreview(item.id));
    } catch (error) {
      useUi.getState().handle(error);
    } finally {
      setPreviewing(false);
    }
  }

  return (
    <>
      <Button
        size="small"
        onClick={() => {
          setOffset(0);
          setOpen(true);
        }}
      >
        {t("产物")}
      </Button>
      <Drawer
        open={open}
        title={t("产物")}
        width="min(540px, 100vw)"
        onClose={() => {
          setOpen(false);
          setPreview(null);
        }}
      >
        {failed ? (
          <Button onClick={() => setRetry((value) => value + 1)}>{t("重试")}</Button>
        ) : !page ? (
          <Spin />
        ) : !page.items.length ? (
          <p>{t("还没有产物。")}</p>
        ) : (
          <ul>
            {page.items.map((item) => {
              const filename = item.path.split("/").pop() || item.path;
              return (
                <li key={item.id}>
                  <span style={{overflowWrap: "anywhere"}}>{item.path}</span>{" "}
                  <Space wrap>
                    {filename.toLowerCase().endsWith(".docx") && (
                      <Button size="small" disabled={previewing} onClick={() => void openPreview(item)}>
                        {t("预览")}
                      </Button>
                    )}
                    <Button
                      size="small"
                      onClick={() =>
                        void downloadArtifact(item.id, filename).catch((error) =>
                          useUi.getState().handle(error),
                        )
                      }
                    >
                      {t("下载")}
                    </Button>
                    <Button
                      size="small"
                      disabled={busy}
                      onClick={() => {
                        onReference(item);
                        setOpen(false);
                      }}
                    >
                      {t("添加为输入")}
                    </Button>
                  </Space>
                </li>
              );
            })}
          </ul>
        )}
        {page && page.total > pageSize && (
          <Space>
            <Button
              disabled={offset === 0}
              onClick={() => setOffset((value) => value - pageSize)}
              aria-label={t("上一页")}
            >
              ←
            </Button>
            <Button
              disabled={offset + pageSize >= page.total}
              onClick={() => setOffset((value) => value + pageSize)}
              aria-label={t("下一页")}
            >
              →
            </Button>
          </Space>
        )}
      </Drawer>
      <Modal
        open={open && preview !== null}
        title={preview?.filename}
        footer={null}
        width={860}
        onCancel={() => setPreview(null)}
      >
        <pre style={{maxHeight: "60vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}>
          {preview?.markdown}
        </pre>
      </Modal>
    </>
  );
}
