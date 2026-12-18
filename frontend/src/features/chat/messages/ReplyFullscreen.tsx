import {Maximize2} from "lucide-react";
import {useState} from "react";
import {Modal, Tooltip, UnstyledButton} from "@prism/ui";
import {usePreferences} from "../../../preferences/Preferences";
import {Markdown} from "./markdown";
import "./chat-messages.css";

/** 在独立的 80% 视口弹层里阅读整段回答。 */
export function ReplyFullscreenButton({content}: {content: string}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  if (!content.trim()) return null;
  return (
    <>
      <Tooltip title={t("全屏查看")}>
        <UnstyledButton
          type="button"
          className="chat-tool-toggle"
          aria-label={t("全屏查看")}
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        >
          <Maximize2 size={15} aria-hidden="true" />
        </UnstyledButton>
      </Tooltip>
      <Modal
        footer={null}
        open={open}
        onOpenChange={setOpen}
        title={t("查看回答")}
        closeLabel={t("关闭")}
        width="80vw"
        className="chat-reply-fullscreen"
      >
        <div className="chat-reply-fullscreen-body">
          <Markdown content={content} />
        </div>
      </Modal>
    </>
  );
}
