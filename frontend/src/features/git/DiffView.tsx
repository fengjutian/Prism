import {useMemo} from "react";
import {DiffViewer, Empty, Spin, type DiffLine} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {flattenDiff, parseUnifiedDiff} from "./diff";

/** 单次最多画多少行。超过这个量级浏览器会卡，剩下的让用户去终端看。 */
const MAX_ROWS = 3000;

export function DiffView({
  body,
  loading,
  error,
  emptyText,
}: {
  body: string;
  loading: boolean;
  error: string | null;
  emptyText: string;
}) {
  const {t} = usePreferences();
  const parsed = useMemo(() => parseUnifiedDiff(body), [body]);
  const rows = useMemo(() => flattenDiff(parsed), [parsed]);
  const shown = rows.length > MAX_ROWS ? rows.slice(0, MAX_ROWS) : rows;

  if (loading) {
    return (
      <div className="git-diff-state">
        <Spin />
      </div>
    );
  }
  if (error) {
    return <div className="git-diff-state is-error">{error}</div>;
  }
  if (parsed.binary) {
    return <div className="git-diff-state">{t("二进制文件没有文本差异")}</div>;
  }
  if (!shown.length) {
    return (
      <div className="git-diff-state">
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={emptyText} />
      </div>
    );
  }

  const lines: DiffLine[] = shown.map((row) => ({
    kind: row.kind === "add" ? "add" : row.kind === "del" ? "remove" : "context",
    oldLine: "old" in row ? (row.old ?? undefined) : undefined,
    newLine: "new" in row ? (row.new ?? undefined) : undefined,
    content: row.text || "\u00a0",
  }));
  return (
    <div className="git-diff-scroll">
      <div className="git-diff-body">
        <DiffViewer lines={lines} />
        {rows.length > MAX_ROWS && (
          <div className="git-diff-more">{t("差异过大，只显示前 {0} 行", MAX_ROWS)}</div>
        )}
      </div>
    </div>
  );
}
