import {Drawer} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";
import {RunLogsPanel} from "./RunLogsPanel";

/** 右侧运行日志抽屉：由 `useUi.openRunLogs` 触发，点击「查看运行日志」不离开当前页面。 */
export function RunLogsDrawer() {
  const {t} = usePreferences();
  const lookup = useUi((state) => state.runLogLookup);
  const close = useUi((state) => state.closeRunLogs);
  return (
    <Drawer
      title={t("运行日志")}
      open={!!lookup}
      placement="right"
      width="min(100vw, 780px)"
      className="run-logs-drawer"
      styles={{body: {padding: 0}}}
      onClose={close}
    >
      {lookup && <RunLogsPanel key={lookup} initialId={lookup} />}
    </Drawer>
  );
}
