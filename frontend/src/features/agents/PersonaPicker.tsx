import {UnstyledButton} from "@prism/ui";
import {useEffect, useState} from "react";
import {Check, Compass} from "lucide-react";
import {Tooltip, App, Button, Empty, Input, Modal, Space, Tag, Typography} from "@prism/ui";
import {api} from "../../api";
import type {Agent, Persona} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./PersonaPicker.css";

/**
 * 从 MBTI 人设创建 Agent。
 *
 * 人设是**创建时**的一次性设定：创建出来就是普通 Agent（人设正文写进了
 * system prompt），之后可以随便改——就像从模板创建一样，人设不产生执行能力。
 */
export function PersonaPicker({
  open,
  onClose,
  onCreated,
  onError,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (agent: Agent) => void;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [selected, setSelected] = useState<Persona | null>(null);
  const [preview, setPreview] = useState("");
  const [name, setName] = useState("");
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!open) return;
    setSelected(null);
    setPreview("");
    setName("");
    let stale = false;
    setLoading(true);
    api
      .personas()
      .then((page) => {
        if (!stale) setPersonas(page.personas);
      })
      .catch(onError)
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [open, onError]);

  // 选中一个类型就拉渲染后的正文——直接看渲染结果比看档案字段有用。
  useEffect(() => {
    if (!selected) {
      setPreview("");
      return;
    }
    let stale = false;
    api
      .personaPreview(selected.code)
      .then((result) => {
        if (!stale) setPreview(result.preview);
      })
      .catch(onError);
    return () => {
      stale = true;
    };
  }, [selected, onError]);

  async function create() {
    if (!selected) return;
    setCreating(true);
    try {
      const result = await api.instantiatePersona(selected.code, {
        name: name.trim() || undefined,
      });
      message.success(t("已按人设创建 Agent。"));
      onCreated(result.agent);
      onClose();
    } catch (error) {
      onError(error);
    } finally {
      setCreating(false);
    }
  }

  return (
    <Modal open={open} onCancel={onClose} width={820} footer={null} title={t("按人设创建")}>
      <Space direction="vertical" size={12} align="stretch">
        <div className="persona-picker-grid">
          <div className="persona-picker-list">
            {personas.map((item) => (
              <UnstyledButton
                key={item.code}
                type="button"
                className="persona-picker-option"
                aria-pressed={selected?.code === item.code}
                onClick={() => {
                  setSelected(item);
                  setName(item.name_zh);
                }}
              >
                <span className="persona-picker-icon" aria-hidden="true">
                  <Compass size={17} />
                </span>
                <span className="persona-picker-option-text">
                  <span className="persona-picker-option-title">
                    <strong>
                      {item.code} · {item.name_zh}
                    </strong>
                    <Tag bordered={false}>{item.nickname_zh}</Tag>
                  </span>
                  <Tooltip title={item.summary_zh}>
                    <span className="persona-picker-summary">{item.summary_zh}</span>
                  </Tooltip>
                </span>
                <Check className="persona-picker-check" size={16} aria-hidden="true" />
              </UnstyledButton>
            ))}
            {!loading && !personas.length && (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有匹配的模板。")} />
            )}
          </div>

          <div className="persona-picker-preview">
            {selected ? (
              <Space direction="vertical" size={10} align="stretch">
                <Typography.Text strong>
                  {selected.code} · {selected.name_zh}（{selected.name_en}）
                </Typography.Text>
                <Typography.Paragraph type="secondary" style={{marginBottom: 0}}>
                  {selected.summary_zh}
                </Typography.Paragraph>
                <Typography.Text type="secondary">{selected.descriptors_zh}</Typography.Text>
                <Typography.Text strong>{t("行为风格")}</Typography.Text>
                <pre style={{whiteSpace: "pre-wrap", wordBreak: "break-word", margin: 0, fontSize: 12}}>
                  {preview}
                </pre>
              </Space>
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("选一个人设类型")} />
            )}
          </div>
        </div>

        <div className="agent-picker-actions">
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("Agent 名称")}
            disabled={!selected}
          />
          <Button type="primary" onClick={() => void create()} loading={creating} disabled={!selected}>
            {t("创建")}
          </Button>
        </div>
      </Space>
    </Modal>
  );
}
