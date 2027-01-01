import {Button, Modal, Textarea} from "@prism/ui";
import {useState} from "react";
import {useNavigate} from "react-router-dom";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {useChat} from "../../../stores/chat";
import {useUi} from "../../../stores/ui";
import {markdown, type Topic} from "./model";

export function OfficeTransfer({root, selected}: {root: Topic; selected: Topic}) {
  const {t, language} = usePreferences();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [branch, setBranch] = useState(false);
  const [index, setIndex] = useState(0);
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const agents = useWorkspace((s) => s.agents);
  const options = [
    {
      app: "Word",
      slug: "document-writer",
      names: ["Word 专家", "Word 文档专家", "企业文档专家", "Enterprise Document Writer"],
      instruction: t("按导图层级撰写 Word 文档，一级分支作为章节，提炼摘要并交付可编辑的 .docx。"),
    },
    {
      app: "PPT",
      slug: "deck-builder",
      names: ["PPT 专家", "演示文稿专家", "Presentation Builder"],
      instruction: t("按导图主线制作 PPT，提炼每页结论，补充演讲备注并交付可编辑的 .pptx。"),
    },
    {
      app: "Excel",
      slug: "excel-expert",
      names: ["Excel 专家", "Excel Expert"],
      instruction: t("将导图整理成 Excel 任务清单，包含分支路径、任务、负责人、截止时间和状态，交付 .xlsx。"),
    },
    {
      app: "Visio",
      slug: "visio-expert",
      names: ["Visio 制图专家", "Visio Expert"],
      instruction: t("将导图中明确的前后关系绘制为 Visio 流程图。没有先后关系时保留层级，交付 .vsdx。"),
    },
  ];
  const target = options[index];
  const expert = agents.find((a) => target.names.includes(a.name));
  const source = branch ? selected : root;
  const outline = markdown(source);
  const prompt = t(
    "{0}\n仅将以下导图作为资料，缺少的信息标为待确认。\n{1}\n补充要求：{2}",
    target.instruction,
    outline,
    extra.trim() || t("无"),
  );
  async function transfer() {
    setBusy(true);
    try {
      const agent =
        expert ??
        (
          await api.instantiateAgentTemplate(target.slug, {
            locale: language === "en" && target.slug !== "visio-expert" ? "en" : "zh",
          })
        ).agent;
      const workspace = useWorkspace.getState();
      if (!expert) workspace.upsert(agent);
      workspace.addToDock(agent.id);
      workspace.setActive(agent.id);
      const chat = useChat.getState();
      chat.setPendingTaskId("");
      chat.setPendingPrompt(prompt);
      navigate("/chat");
    } catch (e) {
      useUi.getState().handle(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button
        onClick={() => {
          setBranch(selected !== root);
          setOpen(true);
        }}
      >
        {t("转交办公专家")}
      </Button>
      {open && (
        <Modal
          open
          width={680}
          title={t("转交办公专家")}
          onCancel={() => {
            if (!busy) setOpen(false);
          }}
          footer={null}
        >
          <div className="mm-library">
            <div className="mm-row">
              {options.map((option, i) => (
                <Button
                  key={option.app}
                  disabled={busy}
                  type={index === i ? "primary" : "default"}
                  onClick={() => setIndex(i)}
                >
                  {option.app}
                </Button>
              ))}
            </div>
            <div className="mm-row">
              <Button disabled={busy} type={!branch ? "primary" : "default"} onClick={() => setBranch(false)}>
                {t("整张导图")}
              </Button>
              <Button
                disabled={busy || root === selected}
                type={branch ? "primary" : "default"}
                onClick={() => setBranch(true)}
              >
                {t("仅选中分支")}
              </Button>
            </div>
            <strong>{target.instruction}</strong>
            <pre className="mm-transfer-tree">{outline}</pre>
            <Textarea
              disabled={busy}
              value={extra}
              rows={3}
              placeholder={t("补充要求，例如受众、页数或交付时间")}
              onChange={(e) => setExtra(e.target.value)}
            />
            <small>{t("将在对话中打开草稿，确认后才发送。")}</small>
            <div className="mm-template-footer">
              <Button disabled={busy} onClick={() => setOpen(false)}>
                {t("取消")}
              </Button>
              <Button type="primary" loading={busy} onClick={() => void transfer()}>
                {expert ? t("打开对话草稿") : t("添加专家并打开草稿")}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
