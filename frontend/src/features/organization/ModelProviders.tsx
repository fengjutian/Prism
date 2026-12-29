import {Checkbox, Textarea} from "@prism/ui";
import {useEffect, useMemo, useState} from "react";
import {ArrowRight, Plus, Trash2} from "lucide-react";
import {api} from "../../api";
import {AutoComplete, Button, Modal, Input, BasicTable} from "@prism/ui";
import {App, Select as ModelSelect, Tabs, Tag} from "@prism/ui";
import type {LocalModelProvider, ModelFailoverPolicy, ModelFailoverRule, ProviderPreset} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {
  buildProviderSavePayload,
  capabilityDraftFromProvider,
  emptyCapabilityDraft,
  ModelCapabilitiesEditor,
  presetCapabilityDraft,
} from "./ModelCapabilitiesEditor";
import type {CapabilityDraft} from "./ModelCapabilitiesEditor";
import {PptModelPreview} from "./PptModelPreview";
import "./model-providers.css";

/**
 * 预设的兜底清单：前端原来硬编码的那 4 个。
 *
 * 正常情况下预设以 `GET /api/v1/models/presets` 为准（那边还有 anthropic、
 * ollama，并且带能力与推理元数据）；后端读不到时用这份兜底，预设区不会变空。
 */
const fallbackPresets: ProviderPreset[] = [
  {
    id: "deepseek",
    name: "DeepSeek",
    base_url: "https://api.deepseek.com",
    kind: "openai_compatible",
    protocol: "openai_chat_completions",
    auth_style: "bearer",
    models: ["deepseek-v4-pro", "deepseek-flash"],
    capabilities: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
    reasoning: {adapter: null, modes: [], efforts: []},
  },
  {
    id: "minimax",
    name: "MiniMax",
    base_url: "https://api.minimax.io/v1",
    kind: "openai_compatible",
    protocol: "openai_chat_completions",
    auth_style: "bearer",
    models: ["MiniMax-M3.1-Flash"],
    capabilities: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
    reasoning: {adapter: null, modes: [], efforts: []},
  },
  {
    id: "kimi",
    name: "Kimi",
    base_url: "https://api.moonshot.cn/v1",
    kind: "openai_compatible",
    protocol: "openai_chat_completions",
    auth_style: "bearer",
    models: ["kimi-k2.5"],
    capabilities: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
    reasoning: {adapter: null, modes: [], efforts: []},
  },
  {
    id: "qwen",
    name: "Qwen",
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    kind: "openai_compatible",
    protocol: "openai_chat_completions",
    auth_style: "bearer",
    models: ["qwen-plus"],
    capabilities: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
    reasoning: {adapter: "dashscope", modes: ["auto", "enabled", "disabled"], efforts: ["1024", "8192"]},
  },
];
const blank: LocalModelProvider = {
  id: "",
  name: "",
  base_url: "",
  enabled: false,
  models: [],
  has_key: false,
};

type DefaultModelSource = "catalog" | "env" | "unset";

export function ModelProviders({onError}: {onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [providers, setProviders] = useState<LocalModelProvider[]>([]);
  const [presets, setPresets] = useState<ProviderPreset[]>(fallbackPresets);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [draft, setDraft] = useState<LocalModelProvider | null>(null);
  const [key, setKey] = useState("");
  const [modelText, setModelText] = useState("");
  const [capDraft, setCapDraft] = useState<CapabilityDraft>(emptyCapabilityDraft());
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [defaultModel, setDefaultModel] = useState("");
  const [defaultSource, setDefaultSource] = useState<DefaultModelSource>("unset");
  const [savingDefault, setSavingDefault] = useState(false);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [failover, setFailover] = useState<ModelFailoverPolicy>({rules: []});
  const [savingFailover, setSavingFailover] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: loadAttempt 是重试信号，效果体内无需读取
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
    setLoading(true);
    setLoadError(null);
    api
      .localModelProviders(signal)
      .then((items) => {
        if (!controller.signal.aborted) setProviders(items);
      })
      .catch((error) => {
        if (!controller.signal.aborted) setLoadError(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [loadAttempt]);

  /** 预设清单以后端为准；读不到就用本地兜底清单，预设区不会变空。 */
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
    api
      .modelPresets(signal)
      .then((items) => {
        if (controller.signal.aborted || !items.length) return;
        setPresets(items);
      })
      .catch(() => {
        /* 后端不可达：沿用兜底清单 */
      });
    return () => controller.abort();
  }, []);

  /** 推理档位提示：按适配器归拢预设的 `reasoning.efforts`，给 effort 输入框做 datalist。 */
  const effortHints = useMemo(() => {
    const hints: Record<string, string[]> = {};
    for (const preset of presets) {
      const adapter = preset.reasoning?.adapter;
      if (!adapter) continue;
      const list = hints[adapter] ?? [];
      for (const effort of preset.reasoning?.efforts ?? []) {
        if (!list.includes(effort)) list.push(effort);
      }
      hints[adapter] = list;
    }
    return hints;
  }, [presets]);

  /** 默认模型与可选模型清单都是可选能力：拿不到只影响填写便利性，不阻塞供应商管理。 */
  useEffect(() => {
    let stale = false;
    api
      .defaultModel()
      .then((result) => {
        if (stale) return;
        setDefaultModel(result.model);
        setDefaultSource(result.source);
      })
      .catch(() => {
        /* 读不到就保持空，保存时会给出真实错误 */
      });
    api
      .enabledModels()
      .then((result) => {
        if (!stale) setModelOptions(result.models);
      })
      .catch(() => {
        /* 模型目录不可用时仍可手填模型名 */
      });
    api
      .modelFailover()
      .then((result) => {
        if (stale) return;
        setFailover(result);
      })
      .catch(() => {
        /* 未配置时保持空策略。 */
      });
    return () => {
      stale = true;
    };
  }, []);

  async function saveDefault() {
    if (savingDefault) return;
    setSavingDefault(true);
    try {
      const result = await api.saveDefaultModel(defaultModel.trim());
      setDefaultModel(result.model);
      setDefaultSource(result.source);
    } catch (error) {
      onError(error);
    } finally {
      setSavingDefault(false);
    }
  }

  async function saveFailover() {
    if (savingFailover) return;
    setSavingFailover(true);
    try {
      const saved = await api.saveModelFailover({
        rules: failover.rules.map((rule) => ({
          id: rule.id,
          primary_model: rule.primary_model.trim(),
          fallback_models: rule.fallback_models,
        })),
      });
      setFailover(saved);
      message.success(t(saved.rules.length ? "自动模型切换规则已保存。" : "自动模型切换已关闭。"));
    } catch (error) {
      onError(error);
    } finally {
      setSavingFailover(false);
    }
  }

  function defaultModelHint(): string {
    if (defaultSource === "catalog") return t("生效中：来自模型目录设置。");
    if (defaultSource === "env") return t("当前取自环境变量 MODEL_NAME；保存后以这里为准。");
    return t("未设置默认模型，新建 Agent 时需要手动填写。");
  }

  const failoverModelOptions = useMemo(
    () =>
      [
        ...new Set([
          ...modelOptions,
          ...failover.rules.flatMap((rule) => [rule.primary_model, ...rule.fallback_models]),
        ]),
      ]
        .filter(Boolean)
        .map((model) => ({value: model, label: model})),
    [failover, modelOptions],
  );

  function updateFailoverRule(index: number, next: ModelFailoverRule) {
    setFailover({rules: failover.rules.map((rule, ruleIndex) => (ruleIndex === index ? next : rule))});
  }

  function addFailoverRule() {
    setFailover({
      rules: [...failover.rules, {id: crypto.randomUUID(), primary_model: "", fallback_models: []}],
    });
  }

  function removeFailoverRule(index: number) {
    setFailover({rules: failover.rules.filter((_, ruleIndex) => ruleIndex !== index)});
  }

  function open(provider: LocalModelProvider, existing = false) {
    setDraft(provider);
    setEditing(existing);
    setKey("");
    setModelText(provider.models.join("\n"));
    setCapDraft(capabilityDraftFromProvider(provider.capabilities));
  }

  /** 点预设卡片：填表，并把预设的能力与推理适配器带进能力配置区当初值。 */
  function openPreset(preset: ProviderPreset) {
    const existing = providers.find((item) => item.id === preset.id);
    if (existing) {
      open(existing, true);
      return;
    }
    open(
      {...blank, id: preset.id, name: preset.name, base_url: preset.base_url, models: [...preset.models]},
      false,
    );
    setCapDraft(presetCapabilityDraft(preset));
  }

  async function save(test = false) {
    if (!draft || busy) return;
    if (!editing && providers.some((provider) => provider.id === draft.id)) {
      message.error(t("供应商 ID 已存在，请从列表编辑。"));
      return;
    }
    setBusy(true);
    try {
      // **能力没被改过就不发 capabilities 键**：后端收到 None 表示不动能力。
      const payload = buildProviderSavePayload(
        {
          name: draft.name,
          base_url: draft.base_url,
          api_key: key.trim() || undefined,
          enabled: draft.enabled,
          models: modelText
            .split(/\r?\n/)
            .map((model) => model.trim())
            .filter(Boolean),
        },
        capDraft,
      );
      const saved = await api.saveModelProvider(draft.id, payload);
      setProviders((items) => [...items.filter((item) => item.id !== saved.id), saved]);
      void api
        .enabledModels()
        .then((result) => setModelOptions(result.models))
        .catch(() => setModelOptions([]));
      setKey("");
      setCapDraft(capabilityDraftFromProvider(saved.capabilities));
      if (test) {
        setDraft(saved);
        setEditing(true);
        const result = await api.testModelProvider(saved.id);
        const models = [...new Set(result.models)]
          .filter((model) => `local:${saved.id}:${model}`.length <= 120 && !/[\s*]/.test(model))
          .slice(0, 200);
        if (models.length) {
          setModelText(models.join("\n"));
          message.success(t("连接成功，已填入 {0} 个模型。点击保存生效。", models.length));
        } else {
          message.success(t("连接成功，未发现可填入的模型。"));
        }
      } else {
        setDraft(null);
        message.success(t("供应商配置已保存。"));
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  const closeDraft = () => {
    if (busy) return;
    setDraft(null);
    setKey("");
    setCapDraft(emptyCapabilityDraft());
  };

  return (
    <>
      <Tabs
        className="workspace-tabs model-config-tabs"
        lazy
        items={[
          {
            key: "providers",
            label: t("模型供应商"),
            children: (
              <>
                <section className="knowledge-list-panel model-provider-setup" aria-label={t("供应商预设")}>
                  <div className="model-provider-heading">
                    <h3>{t("供应商预设")}</h3>
                    <Button
                      icon={<Plus size={16} aria-hidden="true" />}
                      disabled={loading || !!loadError}
                      onClick={() => open(blank)}
                    >
                      {t("自定义供应商")}
                    </Button>
                  </div>
                  <div className="model-provider-grid">
                    {presets.map((preset) => {
                      const existing = providers.find((item) => item.id === preset.id);
                      return (
                        <Button
                          key={preset.id}
                          className="model-provider-card"
                          data-provider={preset.id}
                          disabled={loading || !!loadError}
                          onClick={() => openPreset(preset)}
                        >
                          <span className="model-provider-logo" aria-hidden="true">
                            {preset.name.slice(0, 1)}
                          </span>
                          <span>
                            <strong>{preset.name}</strong>
                            <small>{existing ? t("编辑") : t("配置")}</small>
                          </span>
                        </Button>
                      );
                    })}
                  </div>
                </section>
                <section className="knowledge-list-panel default-model-panel">
                  <h3>{t("默认模型")}</h3>
                  <div className="knowledge-list-toolbar">
                    <AutoComplete
                      options={modelOptions.map((model) => ({value: model}))}
                      value={defaultModel}
                      maxLength={120}
                      aria-label={t("默认模型")}
                      placeholder={t("例如 local:deepseek:deepseek-v4-pro")}
                      onChange={(value) => setDefaultModel(value)}
                    />
                    <Button variant="primary" disabled={savingDefault} onClick={() => void saveDefault()}>
                      {savingDefault ? t("保存中…") : t("保存默认模型")}
                    </Button>
                  </div>
                  <p className="muted">{t("新建 Agent 时未指定模型就用它；清空后保存等于取消设置。")}</p>
                  <p className="muted" role="status">
                    {defaultModelHint()}
                  </p>
                </section>
                <section className="knowledge-list-panel model-provider-table-panel" aria-busy={loading}>
                  <BasicTable aria-label={t("模型供应商")}>
                    <thead>
                      <tr>
                        {["名称", "API 地址", "密钥", "状态", "模型", "操作"].map((label) => (
                          <th key={label} scope="col">
                            {t(label)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {providers.map((item) => (
                        <tr key={item.id}>
                          <td>{item.name}</td>
                          <td>{item.base_url}</td>
                          <td>{t(item.has_key ? "已配置" : "未配置")}</td>
                          <td>
                            <Tag color={item.enabled ? "success" : "default"}>
                              {item.enabled ? t("启用") : t("停用")}
                            </Tag>
                          </td>
                          <td>{item.models.length}</td>
                          <td>
                            <Button variant="link" onClick={() => open(item, true)}>
                              {t("编辑")}
                            </Button>
                          </td>
                        </tr>
                      ))}
                      {loadError && (
                        <tr>
                          <td colSpan={6}>
                            <span role="alert">
                              {t("模型供应商")} · {t("数据未加载")} · {loadError}
                            </span>{" "}
                            <Button onClick={() => setLoadAttempt((attempt) => attempt + 1)}>
                              {t("重试")}
                            </Button>
                          </td>
                        </tr>
                      )}
                      {!providers.length && !loadError && (
                        <tr>
                          <td colSpan={6}>{t(loading ? "加载中…" : "还没有模型供应商。")}</td>
                        </tr>
                      )}
                    </tbody>
                  </BasicTable>
                </section>
              </>
            ),
          },
          {
            key: "failover",
            label: t("自动模型切换"),
            children: (
              <section className="knowledge-list-panel model-failover-panel" aria-label={t("自动模型切换")}>
                <div className="model-failover-heading">
                  <div>
                    <h3>{t("自动模型切换")}</h3>
                    <p className="muted">
                      {t("主模型在重试后仍遇到 429、5xx 或上游不可用时，按顺序尝试备用模型。")}
                    </p>
                  </div>
                  <div className="model-failover-actions">
                    <Button
                      icon={<Plus size={16} aria-hidden="true" />}
                      disabled={savingFailover}
                      onClick={addFailoverRule}
                    >
                      {t("新建切换规则")}
                    </Button>
                    <Button variant="primary" disabled={savingFailover} onClick={() => void saveFailover()}>
                      {savingFailover ? t("保存中…") : t("保存全部规则")}
                    </Button>
                  </div>
                </div>
                {!failover.rules.length && (
                  <div className="model-failover-empty">
                    <strong>{t("还没有切换规则")}</strong>
                    <span className="muted">{t("新建规则后，为一个主模型设置有序备用模型。")}</span>
                  </div>
                )}
                <div className="model-failover-rules">
                  {failover.rules.map((rule, ruleIndex) => (
                    <section className="model-failover-rule" key={rule.id}>
                      <div className="model-failover-rule-heading">
                        <strong>{t("切换规则 {0}", ruleIndex + 1)}</strong>
                        <Button
                          variant="link"
                          icon={<Trash2 size={16} aria-hidden="true" />}
                          aria-label={t("删除切换规则 {0}", ruleIndex + 1)}
                          onClick={() => removeFailoverRule(ruleIndex)}
                        >
                          {t("删除")}
                        </Button>
                      </div>
                      <fieldset className="model-failover-route">
                        <legend className="model-failover-route-title">{t("当前切换顺序")}</legend>
                        <span className="model-route-node is-primary">
                          <small>{t("主模型")}</small>
                          <strong>{rule.primary_model || t("未选择")}</strong>
                        </span>
                        {rule.fallback_models.map((model, fallbackIndex) => (
                          <span className="model-route-step" key={model}>
                            <ArrowRight size={18} aria-hidden="true" />
                            <span className="model-route-node">
                              <small>{t("备用 {0}", fallbackIndex + 1)}</small>
                              <strong>{model}</strong>
                            </span>
                          </span>
                        ))}
                      </fieldset>
                      <div className="model-failover-fields">
                        <div className="model-failover-field">
                          <span>{t("主模型")}</span>
                          <ModelSelect
                            aria-label={t("规则 {0} 的主模型", ruleIndex + 1)}
                            value={rule.primary_model}
                            allowClear
                            placeholder={t("选择主模型")}
                            options={failoverModelOptions.filter(
                              (option) =>
                                option.value === rule.primary_model ||
                                !failover.rules.some(
                                  (other, otherIndex) =>
                                    otherIndex !== ruleIndex && other.primary_model === option.value,
                                ),
                            )}
                            onChange={(value) => {
                              const primary = typeof value === "string" ? value : "";
                              updateFailoverRule(ruleIndex, {
                                ...rule,
                                primary_model: primary,
                                fallback_models: rule.fallback_models.filter((model) => model !== primary),
                              });
                            }}
                          />
                        </div>
                        <div className="model-failover-field">
                          <span>{t("备用模型（按选择顺序尝试）")}</span>
                          <ModelSelect
                            aria-label={t("规则 {0} 的备用模型", ruleIndex + 1)}
                            mode="multiple"
                            allowClear
                            value={rule.fallback_models}
                            placeholder={t("选择一个或多个备用模型")}
                            options={failoverModelOptions.filter(
                              (option) => option.value !== rule.primary_model,
                            )}
                            onChange={(value) =>
                              updateFailoverRule(ruleIndex, {
                                ...rule,
                                fallback_models: (value as string[] | undefined) ?? [],
                              })
                            }
                          />
                        </div>
                      </div>
                    </section>
                  ))}
                </div>
              </section>
            ),
          },
          {key: "image-generation", label: t("AI 生图服务"), children: <PptModelPreview kind="image" />},
          {key: "visual-review", label: t("独立视觉评审模型"), children: <PptModelPreview kind="review" />},
        ]}
      />
      {draft && (
        <Modal
          footer={null}
          open
          wide
          title={draft.name || t("自定义供应商")}
          closeLabel={t("关闭")}
          closeDisabled={busy}
          onOpenChange={(open) => {
            if (!open) closeDraft();
          }}
        >
          <form
            className="ui-dialog-form model-provider-dialog"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <label className="model-provider-field">
              {t("供应商 ID")}
              <Input
                required
                pattern="[a-z][a-z0-9-]{0,39}"
                readOnly={editing}
                value={draft.id}
                onChange={(event) => setDraft({...draft, id: event.target.value})}
              />
            </label>
            <label className="model-provider-field">
              {t("名称")}
              <Input
                required
                maxLength={80}
                value={draft.name}
                onChange={(event) => setDraft({...draft, name: event.target.value})}
              />
            </label>
            <label className="model-provider-field model-provider-field-wide">
              {t("API 地址")}
              <Input
                required
                type="url"
                maxLength={512}
                value={draft.base_url}
                onChange={(event) => setDraft({...draft, base_url: event.target.value})}
              />
            </label>
            <label className="model-provider-field model-provider-field-wide">
              API Key
              <Input
                type="password"
                autoComplete="new-password"
                value={key}
                placeholder={t(draft.has_key ? "已配置，留空保留" : "未配置")}
                onChange={(event) => setKey(event.target.value)}
              />
            </label>
            <label className="model-provider-field model-provider-models-field">
              {t("启用的模型 ID（每行一个）")}
              <Textarea
                className="ctl-input"
                rows={4}
                value={modelText}
                onChange={(event) => setModelText(event.target.value)}
              />
              <small className="muted">{t("测试成功后自动填入发现的模型，点击保存生效。")}</small>
            </label>
            <ModelCapabilitiesEditor
              draft={capDraft}
              onChange={setCapDraft}
              models={modelText
                .split(/\r?\n/)
                .map((model) => model.trim())
                .filter(Boolean)}
              effortHints={effortHints}
            />
            <div className="model-provider-enabled">
              <label style={{display: "inline-flex", alignItems: "center"}}>
                <Checkbox
                  checked={draft.enabled}
                  onCheckedChange={(enabled) => setDraft({...draft, enabled})}
                />
                {t("启用供应商")}
              </label>
            </div>
            <div className="memory-actions model-provider-actions">
              <Button type="button" disabled={busy} onClick={closeDraft}>
                {t("取消")}
              </Button>
              <Button
                disabled={busy}
                onClick={(event) => {
                  if (event.currentTarget.form?.reportValidity()) void save(true);
                }}
              >
                {t("保存并测试连接")}
              </Button>
              <Button type="submit" variant="primary" disabled={busy}>
                {t("保存")}
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
