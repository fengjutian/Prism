import {GitPanel} from "../../features/git/GitPanel";
import {useUi} from "../../stores/ui";

/** 代码仓库：平台划定范围内的仓库操作。没开放 git 能力时面板会说明原因。 */
export function GitPage() {
  const handleError = useUi((state) => state.handle);
  return <GitPanel onError={handleError} />;
}
