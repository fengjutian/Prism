import {useState} from "react";
import {Button, Card, Typography} from "../../shared/ui/kit";
import {usePreferences} from "../../preferences/Preferences";

/** 让终端（Claude Code / Cursor / DSH）接进来的最小配置，地址按当前站点推导。 */
export function MemoryMcpAccess() {
  const {t}=usePreferences();
  const [copied,setCopied]=useState(false);
  const endpoint=`${window.location.origin}/api/v1/mcp/memory`;
  const config=JSON.stringify({
    mcpServers:{memory:{url:endpoint,headers:{Authorization:"Bearer <API_KEY>"}}},
  },null,2);

  async function copy(){
    try{
      await navigator.clipboard.writeText(config);
      setCopied(true);
      window.setTimeout(()=>setCopied(false),2000);
    }catch{
      setCopied(false);
    }
  }

  return <Card size="small" title={t("MCP 接入（多终端共享）")}>
    <p className="muted">
      {t("支持 Streamable HTTP 的 MCP 客户端可以读写同一份租户级记忆；只读接入请使用 viewer 角色的 API Key。")}
    </p>
    <p><Typography.Text code>{endpoint}</Typography.Text></p>
    <pre className="memory-mcp-config">{config}</pre>
    <Button size="small" onClick={()=>void copy()}>{copied?t("已复制"):t("复制配置")}</Button>
  </Card>;
}
