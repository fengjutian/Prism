import {Button, Input, Modal, Switch} from "@prism/ui";
import {LayoutTemplate} from "lucide-react";
import {useMemo, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {MapPreview} from "./MapCanvas";
import {buildTemplate, mapTemplates} from "./templates";
import {type MapDoc, markdown} from "./model";
import "./templates.css";

export function TemplateCenter({apply}: {apply: (doc: MapDoc, prompt: string) => void}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [group, setGroup] = useState("");
  const [id, choose] = useState("");
  const [title, setTitle] = useState("");
  const [examples, include] = useState(true);
  const templates = useMemo(() => mapTemplates(t), [t]);
  const groups = [...new Set(templates.map((item) => item.category))];
  const filtered = templates.filter(
    (item) =>
      (!group || group === item.category) &&
      [item.name, item.goal, ...item.branches.flat()]
        .join(" ")
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  );
  const selected = filtered.find((item) => item.id === id) ?? filtered[0];
  const doc = useMemo(
    () => (selected ? buildTemplate(selected, title, examples) : undefined),
    [selected, title, examples],
  );
  function create() {
    if (!selected || !doc) return;
    const prompt = t(
      "以「{0}」为中心，按以下模板展开。目标：{1}。保留一级分支，用具体内容替换示例，不确定的信息标为待确认。\n{2}",
      doc.root.text,
      selected.goal,
      markdown(doc.root),
    );
    apply(doc, prompt);
    setOpen(false);
    setTitle("");
  }
  return (
    <>
      <Button icon={<LayoutTemplate size={16} />} onClick={() => setOpen(true)}>
        {t("导图模板")}
      </Button>
      {open && (
        <Modal width={1000} title={t("导图模板")} open onCancel={() => setOpen(false)} footer={null}>
          <div className="mm-library">
            <div className="mm-row">
              <Button size="small" type={!group ? "primary" : "default"} onClick={() => setGroup("")}>
                {t("全部模板")}
              </Button>
              {groups.map((g) => (
                <Button
                  size="small"
                  type={g === group ? "primary" : "default"}
                  key={g}
                  onClick={() => setGroup(g)}
                >
                  {g}
                </Button>
              ))}
            </div>
            <div className="mm-catalog">
              <div className="mm-choices">
                <Input
                  aria-label={t("搜索导图模板")}
                  placeholder={t("搜索模板名称、目标或分支")}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
                <div className="mm-template-list">
                  {filtered.map((item) => (
                    <Button key={item.id} aria-pressed={item === selected} onClick={() => choose(item.id)}>
                      <strong>{item.name}</strong>
                      <small>{item.goal}</small>
                    </Button>
                  ))}
                  {!filtered.length && <p>{t("没有匹配的导图模板")}</p>}
                </div>
              </div>
              <div className="mm-sample">
                {doc && selected && (
                  <>
                    <Input
                      aria-label={t("中心主题")}
                      value={title}
                      placeholder={selected.name}
                      maxLength={100}
                      onChange={(e) => setTitle(e.target.value)}
                    />
                    <div className="mm-sample-stage">
                      <MapPreview doc={doc} />
                    </div>
                    <div className="mm-row">
                      <Switch aria-label={t("包含示例子节点")} checked={examples} onChange={include} />
                      {t("包含示例子节点")}
                    </div>
                    <small>{t("使用后会替换当前草稿并填入 AI 提示词，可撤销导图更改。")}</small>
                  </>
                )}
              </div>
            </div>
            <div className="mm-template-footer">
              <Button onClick={() => setOpen(false)}>{t("取消")}</Button>
              <Button disabled={!doc} type="primary" onClick={create}>
                {t("使用此模板")}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
