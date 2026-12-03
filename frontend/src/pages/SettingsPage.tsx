import {useEffect,useState} from "react";
import {useSearchParams} from "react-router-dom";
import {Info,Keyboard,Monitor,RefreshCw,Server,ShieldCheck,Sparkles} from "lucide-react";
import {Alert, Button, Card, Tabs, Typography} from "../shared/ui/kit";
import {PreferenceControls} from "../preferences/PreferenceControls";
import {usePreferences} from "../preferences/Preferences";
import {useServerStatus} from "../desktop/useServerStatus";
import {ServerSettingsDialog} from "../features/client/ServerSettingsDialog";
import {loadClientInfo} from "../desktop/runtime";
import type {NativeClientInfo} from "../desktop/runtime";
import "../desktop/settings.css";

/**
 * 设置页的分栏键。
 *
 * 连接、外观、快捷键、关于之间没有先后关系，堆在一页里只会互相稀释；
 * 用 tabs 分组之后每屏只回答一个问题，URL 里也能直接定位到某一栏：
 * `/settings?tab=connection`。
 */
const TAB_KEYS=["connection","appearance","shortcuts","about"] as const;
type SettingsTab=(typeof TAB_KEYS)[number];

function tabFrom(value:string|null):SettingsTab{
  return TAB_KEYS.includes(value as SettingsTab) ? value as SettingsTab : "connection";
}

/** 偏好设置页：语言与主题会同步到服务端，换设备登录也跟着走。 */
export function SettingsPage() {
  const {t,synced}=usePreferences();
  const server=useServerStatus();
  const [serverOpen,setServerOpen]=useState(false);
  const [native,setNative]=useState<NativeClientInfo|null>(null);
  const [params,setParams]=useSearchParams();
  const tab=tabFrom(params.get("tab"));

  useEffect(()=>{
    let alive=true;
    void loadClientInfo().then((info)=>{ if(alive) setNative(info); }).catch(()=>undefined);
    return ()=>{alive=false;};
  },[]);

  const changeTab=(key:string)=>{
    const next=new URLSearchParams(params);
    next.set("tab",key);
    setParams(next,{replace:true});
  };

  const statusLabel=server.status==="online"?t("服务已连接")
    :server.status==="checking"?t("正在连接…"):t("无法连接服务端");

  return <div className="workspace-page settings-page">
    <Tabs className="settings-tabs" activeKey={tab} onChange={changeTab}
      tabBarExtraContent={<span className="settings-status">
        <span className={`status-dot is-${server.status}`} aria-hidden="true"/>
        {statusLabel}{server.version ? ` · v${server.version}` : ""}
      </span>}
      items={[
        {
          key: "connection",
          label: t("连接"),
          icon: <Server size={16}/>,
          children: <div className="settings-pane">
            <Card size="small" className="settings-card">
              <div className="settings-section-head">
                <span className="settings-section-icon"><Server size={18}/></span>
                <div>
                  <h2>{t("服务器连接")}</h2>
                  <p>{t("客户端通过这个地址访问 Agent Core。")}</p>
                </div>
              </div>
              <div className="settings-server-row">
                <div className="settings-server-address">
                  <span className={`status-dot is-${server.status}`} aria-hidden="true"/>
                  <div>
                    <code>{server.address}</code>
                    <small>
                      {statusLabel}
                      {server.version ? ` · v${server.version}` : ""}
                    </small>
                  </div>
                </div>
                <div className="settings-server-actions">
                  <Button icon={<RefreshCw size={15}/>} onClick={server.check}>{t("重新检测")}</Button>
                  <Button type="primary" onClick={()=>setServerOpen(true)}>{t("更改服务器")}</Button>
                </div>
              </div>
              <div className="settings-meta-grid">
                <div><span>{t("运行环境")}</span><b>{native ? "Tauri" : "Web"}</b></div>
                <div><span>{t("客户端版本")}</span><b>{native?.version ?? "0.1.0"}</b></div>
                <div><span>{t("系统")}</span><b>{native ? `${native.platform} · ${native.arch}` : t("浏览器")}</b></div>
                <div><span>{t("界面组件")}</span><b>Base UI · Lucide</b></div>
              </div>
            </Card>
          </div>,
        },
        {
          key: "appearance",
          label: t("外观"),
          icon: <Monitor size={16}/>,
          children: <div className="settings-pane">
            <Card size="small" className="settings-card">
              <div className="settings-section-head">
                <span className="settings-section-icon"><Monitor size={18}/></span>
                <div>
                  <h2>{t("外观与语言")}</h2>
                  <p>{t("偏好会保存到服务端，换设备登录也会跟着走。")}</p>
                </div>
              </div>
              <div className="settings-preferences"><PreferenceControls/></div>
              <Alert type={synced?"success":"info"} showIcon
                message={synced?t("已同步到服务端"):t("当前只保存在这台设备的浏览器里")}/>
            </Card>
          </div>,
        },
        {
          key: "shortcuts",
          label: t("快捷键"),
          icon: <Keyboard size={16}/>,
          children: <div className="settings-pane">
            <Card size="small" className="settings-card">
              <div className="settings-section-head">
                <span className="settings-section-icon"><Keyboard size={18}/></span>
                <div>
                  <h2>{t("快捷键")}</h2>
                  <p>{t("用键盘在桌面工作区里快速移动。")}</p>
                </div>
              </div>
              <ul className="settings-shortcuts">
                <li><span>{t("搜索或跳转")}</span><kbd>Ctrl / ⌘ K</kbd></li>
                <li><span>{t("关闭弹层")}</span><kbd>Esc</kbd></li>
                <li><span>{t("发送消息")}</span><kbd>Enter</kbd></li>
              </ul>
            </Card>
          </div>,
        },
        {
          key: "about",
          label: t("关于"),
          icon: <Info size={16}/>,
          children: <div className="settings-pane">
            <Card size="small" className="settings-card">
              <div className="settings-about">
                <div className="settings-about-mark"><Sparkles size={22}/></div>
                <div>
                  <h2>Agent Platform Desktop</h2>
                  <Typography.Paragraph type="secondary" style={{margin:"4px 0 0"}}>
                    {t("原生桌面客户端：Tauri 2 + React + TypeScript。界面基于开源组件与 Lucide 图标构建。")}
                  </Typography.Paragraph>
                </div>
                <span className="settings-about-badge"><ShieldCheck size={13}/>{t("本地优先")}</span>
              </div>
            </Card>
          </div>,
        },
      ]}/>
    <ServerSettingsDialog open={serverOpen} onOpenChange={setServerOpen}/>
  </div>;
}
