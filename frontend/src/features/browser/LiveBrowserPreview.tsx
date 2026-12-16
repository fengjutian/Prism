import {UnstyledButton} from "@prism/ui";
import {type MouseEvent, useEffect, useState} from "react";
import {Button} from "@prism/ui";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {getApiBase} from "../../client/config";
import {authedInit, request, tokenStore} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";

export function LiveBrowserPreview({profile}: {profile: string}) {
  const {t} = usePreferences();
  const [frame, setFrame] = useState<{url: string; revision: string | null}>();
  const [failed, setFailed] = useState(false);
  const [interactive, setInteractive] = useState(false);
  const [pending, setPending] = useState(false);
  const [clickError, setClickError] = useState("");
  const sessionPath = `/browser/sessions/${encodeURIComponent(profile)}`;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      try {
        const response = await fetch(
          `${getApiBase()}${sessionPath}/frame`,
          authedInit({signal: controller.signal}, tokenStore.get()),
        );
        if (!response.ok) throw new Error(String(response.status));
        if (response.status !== 204) {
          const image = await response.blob();
          if (!controller.signal.aborted) {
            setFrame({url: URL.createObjectURL(image), revision: response.headers.get("X-Browser-Frame")});
          }
        }
        if (!controller.signal.aborted) timer = window.setTimeout(() => void refresh(), 1000);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [sessionPath]);

  useEffect(() => {
    if (frame) return () => URL.revokeObjectURL(frame.url);
  }, [frame]);

  async function click(event: MouseEvent<HTMLButtonElement>) {
    if (!frame?.revision || pending || event.detail > 1) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = event.detail ? (event.clientX - bounds.left) / bounds.width : 0.5;
    const y = event.detail ? (event.clientY - bounds.top) / bounds.height : 0.5;
    if (x < 0 || x >= 1 || y < 0 || y >= 1) return;
    setPending(true);
    setClickError("");
    try {
      await request(`${sessionPath}/click`, {
        method: "POST",
        body: JSON.stringify({revision: frame.revision, x, y}),
      });
    } catch (error) {
      setClickError(error instanceof Error ? error.message : t("操作失败"));
    } finally {
      setPending(false);
    }
  }

  if (failed) return <p role="status">{t("图片加载失败")}</p>;
  if (!frame) return <p role="status">{t("正在加载图片")}</p>;
  return (
    <div>
      <Button disabled={!frame.revision} onClick={() => setInteractive((value) => !value)}>
        {interactive ? t("结束手动点击") : t("启用手动点击")}
      </Button>
      {clickError && <p role="status">{clickError}</p>}
      <div className="watermark-host">
        {interactive ? (
          <UnstyledButton
            type="button"
            disabled={pending}
            onClick={(event) => void click(event)}
            aria-label={t("点击浏览器画面")}
            style={{display: "block", maxWidth: "100%", padding: 0, border: 0, cursor: "crosshair"}}
          >
            <img className="artifact-image-large" src={frame.url} alt={t("实时预览")} />
          </UnstyledButton>
        ) : (
          <img className="artifact-image-large" src={frame.url} alt={t("实时预览")} />
        )}
        <VisibleWatermark scope={profile} />
      </div>
    </div>
  );
}
