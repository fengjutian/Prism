import {ImagePreview, UnstyledButton} from "@prism/ui";
import {useEffect, useState} from "react";
import {usePreferences} from "../../preferences/Preferences";
import type {Artifact} from "../../types";
import {artifactFilename, artifactImageUrl} from "../artifactMedia";
import {Tooltip, Spin} from "@prism/ui";

/**
 * 产物图片（缩略图 / 大图）。依赖 `preferences`、业务类型与产物接口，
 * 属于**应用组件**，不放进 `shared/ui` 设计系统。
 */

/** 取得图片产物的 object URL；同一个 id 全页共享一份（见 artifactMedia）。 */
function useArtifactImage(id: string) {
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    setUrl(undefined);
    setFailed(false);
    artifactImageUrl(id)
      .then((value) => {
        if (active) setUrl(value);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [id]);

  return {url, failed};
}

/**
 * 列表里的图片缩略图：点开看大图。
 *
 * 缩略图和大图取的是同一份字节（`object-fit: cover` 只改显示方式），
 * 所以「直接预览」不会额外产生一次下载，也不依赖 `download` 接口。
 */
export function ArtifactThumbnail({artifact, onOpen}: {artifact: Artifact; onOpen: () => void}) {
  const {t} = usePreferences();
  const {url, failed} = useArtifactImage(artifact.id);
  const filename = artifactFilename(artifact.path);

  if (failed) {
    return (
      <Tooltip title={filename}>
        <span className="artifact-thumb artifact-thumb-failed">{t("图片加载失败")}</span>
      </Tooltip>
    );
  }
  if (!url) {
    return (
      <span className="artifact-thumb" role="status" aria-label={t("正在加载图片")}>
        <Spin size="small" />
      </span>
    );
  }
  return (
    <Tooltip title={filename}>
      <UnstyledButton
        type="button"
        className="artifact-thumb"
        aria-label={`${t("查看大图")}：${filename}`}
        onClick={onOpen}
      >
        <ImagePreview src={url} alt={filename} loading="lazy" preview={false} />
      </UnstyledButton>
    </Tooltip>
  );
}

/** 大图预览的图片本体（放在 Modal 里用）。 */
export function ArtifactImage({artifact}: {artifact: Pick<Artifact, "id" | "path">}) {
  const {t} = usePreferences();
  const {url, failed} = useArtifactImage(artifact.id);
  const filename = artifactFilename(artifact.path);

  if (failed) return <p role="status">{t("图片加载失败")}</p>;
  if (!url) {
    return (
      <p role="status">
        <Spin size="small" /> {t("正在加载图片")}
      </p>
    );
  }
  return <ImagePreview className="artifact-image-large" src={url} alt={filename} />;
}
