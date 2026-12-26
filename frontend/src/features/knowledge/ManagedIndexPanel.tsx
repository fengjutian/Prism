import {Button, Tag} from "@prism/ui";
import {useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

export function ManagedIndexPanel({baseId, onError}: {baseId: string; onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const [versions, setVersions] = useState<Awaited<ReturnType<typeof api.managedVersions>>>();
  const [busy, setBusy] = useState(false);
  async function load(generation?: number) {
    setBusy(true);
    try {
      if (generation !== undefined) await api.activateManagedVersion(baseId, generation);
      setVersions(await api.managedVersions(baseId));
    } catch (error) {
      setVersions(undefined);
      onError(error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label={t("托管索引")}>
      <Button size="small" disabled={busy} onClick={() => void load()}>
        {t("查看索引版本")}
      </Button>
      {versions?.length === 0 && (
        <small className="muted">{t("暂无托管索引版本")}</small>
      )}
      {versions?.map((v) => (
        <div className="knowledge-drawer-actions" key={v.generation}>
          <span>
            #{v.generation} · {v.model}
          </span>
          {v.active ? (
            <Tag>{t("使用中")}</Tag>
          ) : (
            <Button size="small" disabled={busy} onClick={() => void load(v.generation)}>
              {t("切换到此版本")}
            </Button>
          )}
        </div>
      ))}
    </section>
  );
}
