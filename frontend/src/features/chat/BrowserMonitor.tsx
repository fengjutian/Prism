import {Button, Drawer} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {getApiBase} from "../../client/config";
import {authedInit, tokenStore} from "../../client/transport";
import type {BrowserSession} from "../../types";

import {Monitor} from "lucide-react";
export function BrowserMonitor({agent}: {agent: string}) {
  const [open, set] = useState(false);
  const [profiles, list] = useState<BrowserSession[]>([]);
  const [profile, choose] = useState("");
  const [image, show] = useState("");
  const [note, status] = useState("");
  useEffect(() => {
    if (!open || !agent) return;
    let live = true,
      url = "",
      timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function tick() {
      try {
        if (document.hidden) return;
        if (!profile) {
          const sessions = await api.browserSessions();
          if (live) {
            list(sessions.filter((s) => s.agent_id === agent));
            status("");
          }
          return;
        }
        const response = await fetch(
          getApiBase() + "/browser/sessions/" + encodeURIComponent(profile) + "/frame",
          authedInit({signal: controller.signal, cache: "no-store"}, tokenStore.get()),
        );
        if (!response.ok) throw new Error(String(response.status));
        if (response.status === 204) {
          if (live) {
            show("");
            status("等待新画面");
          }
          return;
        }
        const blob = await response.blob();
        if (!live) return;
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(blob);
        show(url);
        status("");
      } catch {
        if (live) {
          show("");
          status("无法获取画面，请检查会话与浏览器工具权限");
        }
      } finally {
        if (live) timer = setTimeout(() => void tick(), profile ? 1500 : 4000);
      }
    }
    void tick();
    return () => {
      live = false;
      controller.abort();
      clearTimeout(timer);
      if (url) URL.revokeObjectURL(url);
    };
  }, [agent, open, profile]);
  function reset() {
    show("");
    status("");
    choose("");
    list([]);
  }
  return (
    <>
      <Button size="small" icon={<Monitor size={16} />} onClick={() => set(true)}>
        浏览器画面
      </Button>
      <Drawer
        open={open}
        onClose={() => {
          reset();
          set(false);
        }}
        title="浏览器画面"
      >
        <div className="chat-tools">
          <small>仅显示当前 Agent 的会话，可能包含其他对话使用的页面。选择后每 1.5 秒刷新。</small>
          {!profile && !profiles.length && !note && <span>等待浏览器会话…</span>}
          {profiles.map(
            (s) =>
              !profile && (
                <Button
                  key={s.profile}
                  onClick={() => {
                    status("");
                    choose(s.profile);
                  }}
                >
                  {s.profile}
                </Button>
              ),
          )}
          {profile && <Button onClick={reset}>返回会话列表</Button>}
          {note && <small role="status">{note}</small>}
          {image && <img style={{width: "100%", objectFit: "contain"}} alt="浏览器实时画面" src={image} />}
        </div>
      </Drawer>
    </>
  );
}
