import {useMemo} from "react";
import {Empty, Spin} from "../../shared/ui/kit";
import {usePreferences} from "../../preferences/Preferences";
import {flattenDiff, parseUnifiedDiff} from "./diff";
import type {DiffRow} from "./diff";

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

  return (
    <div className="git-diff-scroll">
      <div className="git-diff-body">
        {shown.map((row, index) => (
          <DiffRowView key={`${row.kind}-${index}`} row={row} />
        ))}
        {rows.length > MAX_ROWS && (
          <div className="git-diff-more">{t("差异过大，只显示前 {0} 行", MAX_ROWS)}</div>
        )}
      </div>
    </div>
  );
}

function DiffRowView({row}: {row: DiffRow}) {
  if (row.kind === "hunk") return <div className="git-diff-hunk">{row.text}</div>;
  if (row.kind === "note") return <div className="git-diff-note">{row.text}</div>;
  const sign = row.kind === "add" ? "+" : row.kind === "del" ? "-" : " ";
  return (
    <div className={`git-diff-line is-${row.kind}`}>
      <span className="git-diff-no">{row.old ?? ""}</span>
      <span className="git-diff-no">{row.new ?? ""}</span>
      <span className="git-diff-text">
        <span className="git-diff-sign" aria-hidden="true">
          {sign}
        </span>
        {row.text || "\u00a0"}
      </span>
    </div>
  );
}
