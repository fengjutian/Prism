import {useEffect, useState} from "react";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {getApiBase} from "../../client/config";
import {authedInit, tokenStore} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";

export function LiveBrowserPreview({profile}: {profile: string}) {
  const {t} = usePreferences();
  const [frame, setFrame] = useState<string>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      try {
        const response = await fetch(
          `${getApiBase()}/browser/sessions/${encodeURIComponent(profile)}/frame`,
          authedInit({signal: controller.signal}, tokenStore.get()),
        );
        if (!response.ok) throw new Error(String(response.status));
        if (response.status !== 204) {
          const image = await response.blob();
          if (!controller.signal.aborted) setFrame(URL.createObjectURL(image));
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
  }, [profile]);

  useEffect(() => {
    if (frame) return () => URL.revokeObjectURL(frame);
  }, [frame]);

  if (failed) return <p role="status">{t("图片加载失败")}</p>;
  if (!frame) return <p role="status">{t("正在加载图片")}</p>;
  return (
    <div className="watermark-host">
      <img className="artifact-image-large" src={frame} alt={t("实时预览")} />
      <VisibleWatermark scope={profile} />
    </div>
  );
}
