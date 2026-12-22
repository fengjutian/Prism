import {Button, Drawer} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {useChat} from "../../stores/chat";
import type {WorkspaceListing} from "../../types";

import {FolderTree} from "lucide-react";
export function ProjectFiles({agent}: {agent: string}) {
  const [open, toggle] = useState(false);
  const [path, go] = useState("");
  const [data, load] = useState<WorkspaceListing>();
  const [error, report] = useState("");
  useEffect(() => {
    if (!open) return;
    let active = true;
    load(undefined);
    report("");
    api
      .workspaceListing(agent, path)
      .then((result) => {
        if (active) load(result);
      })
      .catch((err) => {
        if (active) report(String(err));
      });
    return () => {
      active = false;
    };
  }, [agent, open, path]);
  return (
    <>
      <Button size="small" icon={<FolderTree size={16} />} onClick={() => toggle(true)}>
        文件树
      </Button>
      <Drawer title="项目文件" open={open} placement="right" onClose={() => toggle(false)}>
        <div className="chat-tools">
          <div className="chat-tools-nav">
            <Button size="small" onClick={() => go("")}>
              根目录
            </Button>
            {path
              .split("/")
              .filter(Boolean)
              .map((part, i) => (
                <Button
                  key={i}
                  size="small"
                  onClick={() =>
                    go(
                      path
                        .split("/")
                        .slice(0, i + 1)
                        .join("/"),
                    )
                  }
                >
                  {part}
                </Button>
              ))}
          </div>
          {error && <small role="alert">{error}</small>}
          {!data && !error && <small>加载中…</small>}
          {data?.entries.map((entry) => (
            <Button
              key={entry.path}
              type="text"
              style={{justifyContent: "flex-start"}}
              title={entry.path}
              onClick={() => {
                if (entry.type === "dir") {
                  go(entry.path);
                  return;
                }
                const s = useChat.getState();
                s.setInput((s.input ? s.input + "\n" : "") + "@" + entry.path + " ");
                toggle(false);
              }}
            >
              {entry.type === "dir" ? "▸ " : "↳ "}
              {entry.name}
            </Button>
          ))}
          {data?.truncated && <small>当前目录仅显示部分条目</small>}
          <small>点击目录展开，点击文件将相对路径加入输入框。</small>
        </div>
      </Drawer>
    </>
  );
}
