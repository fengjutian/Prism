import {GitRootsPanel} from "../../features/git/GitRootsPanel";
import {useUi} from "../../stores/ui";

/** 仓库目录：平台超管划定「哪些目录允许被 git 操作」。 */
export function GitRootsPage() {
  const handleError = useUi((state) => state.handle);
  return <GitRootsPanel onError={handleError} />;
}
