import {useId, useState} from "react";
import {Eraser, Plus} from "lucide-react";
import {Checkbox} from "@prism/ui";
import {Button, Input, Select, BasicTable} from "@prism/ui";
import type {CapabilityBlock, ModelCapabilities, ProviderPreset} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./model-capabilities.css";

/**
 * 后端 `core/model_capabilities.py` 里的 `Adapter` 字面量。
 *
 * **这 7 个值是唯一合法的**：能力模型是 `extra="forbid"`，多发一个字段名
 * （或自造一个适配器名）整份配置在保存时就被 422 拒。
 */
export const CAPABILITY_ADAPTERS = [
  "openai_reasoning_effort",
  "thinking",
  "openrouter",
  "anthropic_budget",
  "dashscope",
  "status_only",
  "thinking_nested_effort",
] as const;

/** 后端 `ModelCapabilities.mode` 的合法取值。 */
export const CAPABILITY_MODES = ["auto", "enabled", "disabled"] as const;

/** 能力块的 schema 版本（对应后端 `CAPABILITIES_SCHEMA_VERSION`）。 */
export const CAPABILITY_VERSION = 1;

/** 下拉里代表「不设置」的哨兵值：base-ui 的 Select 不接受空串做选项值。 */
const UNSET = "__unset__";

export type CapabilityAdapter = (typeof CAPABILITY_ADAPTERS)[number];
export type CapabilityMode = (typeof CAPABILITY_MODES)[number];

/**
 * 能力草稿。
 *
 * `dirty` 是「用户动过能力配置」的标记：**没动过就不把 `capabilities` 放进
 * 保存请求**——后端 `ProviderInput.capabilities` 为 `None` 表示不动能力，
 * 无条件塞一个空块会把用户没碰过的能力清掉。
 */
export interface CapabilityDraft {
  dirty: boolean;
  /** 供应商级默认能力（对该供应商所有模型生效）；null = 不设默认。 */
  default: ModelCapabilities | null;
  /** 按模型 id 覆盖。键是模型 id，值是覆盖后的能力。 */
  models: Record<string, ModelCapabilities>;
}

/** 保存供应商时的基础字段（与 `api.saveModelProvider` 的入参一致）。 */
export interface ProviderSaveInput {
  name: string;
  base_url: string;
  api_key?: string;
  enabled: boolean;
  models: string[];
}

/** 保存供应商时的完整请求体：`capabilities` 缺省 = 不改能力。 */
export type ProviderSavePayload = ProviderSaveInput & {capabilities?: CapabilityBlock};

export function emptyCapabilityDraft(): CapabilityDraft {
  return {dirty: false, default: null, models: {}};
}

export function isCapabilityAdapter(value: unknown): value is CapabilityAdapter {
  return typeof value === "string" && (CAPABILITY_ADAPTERS as readonly string[]).includes(value);
}

export function isCapabilityMode(value: unknown): value is CapabilityMode {
  return typeof value === "string" && (CAPABILITY_MODES as readonly string[]).includes(value);
}

/**
 * 把任意来源的能力值收敛成后端认得的 6 个字段。
 *
 * 未知字段直接丢掉，未知的 adapter / mode 回落成 `null` / `"auto"`——
 * 保存前就把「一定会被 422 拒」的值拦在这里。
 */
export function normalizeCapabilities(
  value: Partial<ModelCapabilities> | null | undefined,
): ModelCapabilities {
  const effort = typeof value?.effort === "string" ? value.effort.trim() : "";
  const rawMaxInput = value?.max_input_tokens;
  const maxInput =
    typeof rawMaxInput === "number" && Number.isFinite(rawMaxInput) && rawMaxInput > 0
      ? Math.floor(rawMaxInput)
      : null;
  return {
    vision: value?.vision === true,
    embedding: value?.embedding === true,
    rerank: value?.rerank === true,
    max_input_tokens: maxInput,
    adapter: isCapabilityAdapter(value?.adapter) ? value.adapter : null,
    mode: isCapabilityMode(value?.mode) ? value.mode : "auto",
    effort: effort || null,
  };
}

/** 这份能力值是不是「非默认」的（预设带没带值得保存的能力）。 */
/** 输入框里的「最大输入 token」：空串/非正数统一落成 null。 */
function parseOptionalPositiveInt(value: string): number | null {
  const parsed = Number(value);
  if (!value.trim() || !Number.isFinite(parsed) || parsed <= 0) return null;
  return Math.floor(parsed);
}

export function hasMeaningfulCapabilities(value: ModelCapabilities | null | undefined): boolean {
  if (!value) return false;
  const caps = normalizeCapabilities(value);
  return (
    caps.vision ||
    caps.embedding ||
    caps.rerank ||
    caps.max_input_tokens !== null ||
    caps.adapter !== null ||
    caps.mode !== "auto" ||
    caps.effort !== null
  );
}

/**
 * 能力草稿 → 请求体里的 `capabilities`。
 *
 * **没改过就返回 `undefined`**：调用方据此**不带** `capabilities` 键，
 * 后端收到 `None` 就原样保留目录库里已有的能力。
 */
export function buildCapabilityPayload(draft: CapabilityDraft): CapabilityBlock | undefined {
  if (!draft.dirty) return undefined;
  const models: Record<string, ModelCapabilities> = {};
  for (const [model, value] of Object.entries(draft.models)) {
    models[model] = normalizeCapabilities(value);
  }
  return {
    version: CAPABILITY_VERSION,
    default: draft.default ? normalizeCapabilities(draft.default) : null,
    models,
  };
}

/**
 * 组装保存请求体。
 *
 * 只有能力**真的被改过**时才会带上 `capabilities` 键。
 */
export function buildProviderSavePayload(
  input: ProviderSaveInput,
  draft: CapabilityDraft,
): ProviderSavePayload {
  const capabilities = buildCapabilityPayload(draft);
  return capabilities === undefined ? {...input} : {...input, capabilities};
}

/** 后端读回的供应商能力块 → 草稿（没动过，`dirty=false`）。 */
export function capabilityDraftFromProvider(block: CapabilityBlock | undefined | null): CapabilityDraft {
  if (!block) return emptyCapabilityDraft();
  const models: Record<string, ModelCapabilities> = {};
  for (const [model, value] of Object.entries(block.models ?? {})) {
    models[model] = normalizeCapabilities(value);
  }
  return {
    dirty: false,
    default: block.default ? normalizeCapabilities(block.default) : null,
    models,
  };
}

/**
 * 预设 → 能力草稿初值。
 *
 * 预设的 `capabilities` 是扁平的一份，`reasoning.adapter` 是它推荐的推理
 * 适配器：两者合成一份初值填进能力配置区。预设没带任何有用的能力时
 * （比如 deepseek 那种全默认的）保持 `dirty=false`，保存时不会多发配置。
 */
export function presetCapabilityDraft(preset: ProviderPreset): CapabilityDraft {
  const caps = normalizeCapabilities({
    ...(preset.capabilities ?? {}),
    adapter: preset.capabilities?.adapter ?? preset.reasoning?.adapter ?? null,
  });
  if (!hasMeaningfulCapabilities(caps)) return emptyCapabilityDraft();
  return {dirty: true, default: caps, models: {}};
}

export function ModelCapabilitiesEditor({
  draft,
  onChange,
  models,
  effortHints,
}: {
  draft: CapabilityDraft;
  onChange: (next: CapabilityDraft) => void;
  /** 供应商的模型清单（来自「启用的模型 ID」），用于列出可覆盖的模型。 */
  models: string[];
  /** 适配器 → 档位提示（来自预设的 `reasoning.efforts`）。 */
  effortHints: Record<string, string[]>;
}) {
  const {t} = usePreferences();
  const id = useId();
  const [newModel, setNewModel] = useState("");

  const rows = [...new Set([...models, ...Object.keys(draft.models)])];
  const defaultCaps = normalizeCapabilities(draft.default ?? {});

  const adapterOptions = [
    {value: UNSET, label: t("不设置")},
    ...CAPABILITY_ADAPTERS.map((adapter) => ({value: adapter, label: adapter})),
  ];
  const modeOptions = [
    {value: "auto", label: t("自动判断")},
    {value: "enabled", label: t("启用")},
    {value: "disabled", label: t("禁用")},
  ];

  function patchDefault(patch: Partial<ModelCapabilities>) {
    onChange({...draft, dirty: true, default: normalizeCapabilities({...(draft.default ?? {}), ...patch})});
  }

  function patchModel(model: string, patch: Partial<ModelCapabilities>) {
    const current = draft.models[model] ?? normalizeCapabilities(draft.default ?? {});
    onChange({
      ...draft,
      dirty: true,
      models: {...draft.models, [model]: normalizeCapabilities({...current, ...patch})},
    });
  }

  function toggleModel(model: string, enabled: boolean) {
    if (!enabled) {
      const next = {...draft.models};
      delete next[model];
      onChange({...draft, dirty: true, models: next});
      return;
    }
    onChange({
      ...draft,
      dirty: true,
      models: {...draft.models, [model]: normalizeCapabilities(draft.default ?? {})},
    });
  }

  function clearAll() {
    onChange({dirty: true, default: null, models: {}});
  }

  function addModel() {
    const model = newModel.trim();
    if (!model) return;
    setNewModel("");
    if (!draft.models[model]) toggleModel(model, true);
  }

  return (
    <section className="model-capabilities-section" aria-label={t("能力配置")}>
      <div className="model-capabilities-heading">
        <strong>{t("能力配置")}</strong>
        <Button
          icon={<Eraser size={14} aria-hidden="true" />}
          onClick={clearAll}
          disabled={!draft.dirty && !draft.default && !Object.keys(draft.models).length}
        >
          {t("清除能力配置")}
        </Button>
      </div>
      <p className="muted model-capabilities-note">
        {t("能力配置优先于环境变量里的能力标记；标记为向量或重排的模型不能用于聊天。")}
      </p>
      {!draft.dirty && (
        <p className="muted model-capabilities-note">{t("未改动能力配置，保存时不会修改它。")}</p>
      )}

      <div className="model-capabilities-grid">
        <div className="model-capabilities-flags">
          <span className="model-capabilities-flag">
            <Checkbox
              checked={defaultCaps.vision}
              aria-label={t("视觉输入")}
              onCheckedChange={(value) => patchDefault({vision: value === true})}
            />
            {t("视觉输入")}
          </span>
          <span className="model-capabilities-flag">
            <Checkbox
              checked={defaultCaps.embedding}
              aria-label={t("向量")}
              onCheckedChange={(value) => patchDefault({embedding: value === true})}
            />
            {t("向量")}
          </span>
          <span className="model-capabilities-flag">
            <Checkbox
              checked={defaultCaps.rerank}
              aria-label={t("重排")}
              onCheckedChange={(value) => patchDefault({rerank: value === true})}
            />
            {t("重排")}
          </span>
        </div>
        <label className="model-capabilities-field">
          {t("最大输入 token")}
          <Input
            type="number"
            min={1}
            step={1}
            value={defaultCaps.max_input_tokens ?? ""}
            aria-label={t("最大输入 token")}
            placeholder={t("未知")}
            onChange={(event) =>
              patchDefault({max_input_tokens: parseOptionalPositiveInt(event.target.value)})
            }
          />
        </label>
        <label className="model-capabilities-field">
          {t("推理适配器")}
          <Select
            label={t("推理适配器")}
            value={defaultCaps.adapter ?? UNSET}
            options={adapterOptions}
            onChange={(value) => patchDefault({adapter: value === UNSET ? null : value})}
          />
        </label>
        <label className="model-capabilities-field">
          {t("推理模式")}
          <Select
            label={t("推理模式")}
            value={defaultCaps.mode ?? "auto"}
            options={modeOptions}
            onChange={(value) => patchDefault({mode: isCapabilityMode(value) ? value : "auto"})}
          />
        </label>
        <label className="model-capabilities-field">
          {t("推理档位")}
          <Input
            list={`${id}-default-effort`}
            value={defaultCaps.effort ?? ""}
            maxLength={64}
            aria-label={t("推理档位")}
            onChange={(event) => patchDefault({effort: event.target.value})}
          />
          <datalist id={`${id}-default-effort`}>
            {(effortHints[defaultCaps.adapter ?? ""] ?? []).map((effort) => (
              <option key={effort} value={effort} />
            ))}
          </datalist>
        </label>
      </div>
      {(defaultCaps.embedding || defaultCaps.rerank) && (
        <p className="model-capabilities-warning" role="status">
          {t("标记为向量或重排的模型不能用于聊天。")}
        </p>
      )}

      <div className="model-capabilities-heading">
        <strong>{t("按模型覆盖")}</strong>
      </div>
      <div className="model-capabilities-add">
        <Input
          value={newModel}
          maxLength={120}
          aria-label={t("模型 ID")}
          placeholder={t("模型 ID")}
          onChange={(event) => setNewModel(event.target.value)}
        />
        <Button
          icon={<Plus size={14} aria-hidden="true" />}
          disabled={!newModel.trim()}
          onClick={addModel}
        >
          {t("添加模型覆盖")}
        </Button>
      </div>
      <div className="model-capabilities-table">
        {!!rows.length && (
          <BasicTable aria-label={t("按模型覆盖")}>
            <thead>
              <tr>
                {[
                  t("模型"),
                  t("覆盖"),
                  t("视觉输入"),
                  t("向量"),
                  t("重排"),
                  t("最大输入 token"),
                  t("推理适配器"),
                  t("推理模式"),
                  t("推理档位"),
                ].map((label) => (
                  <th key={label} scope="col">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((model, index) => {
                const active = draft.models[model] != null;
                const value = draft.models[model] ?? normalizeCapabilities(draft.default ?? {});
                const hintId = `${id}-model-effort-${index}`;
                return (
                  <tr
                    key={model}
                    className={active ? "model-capabilities-row is-active" : "model-capabilities-row"}
                  >
                    <td className="model-capabilities-model">{model}</td>
                    <td>
                      <Checkbox
                        checked={active}
                        aria-label={`${model} ${t("覆盖")}`}
                        onCheckedChange={(checked) => toggleModel(model, checked === true)}
                      />
                    </td>
                    <td>
                      <Checkbox
                        checked={value.vision}
                        disabled={!active}
                        aria-label={`${model} ${t("视觉输入")}`}
                        onCheckedChange={(checked) => patchModel(model, {vision: checked === true})}
                      />
                    </td>
                    <td>
                      <Checkbox
                        checked={value.embedding}
                        disabled={!active}
                        aria-label={`${model} ${t("向量")}`}
                        onCheckedChange={(checked) => patchModel(model, {embedding: checked === true})}
                      />
                    </td>
                    <td>
                      <Checkbox
                        checked={value.rerank}
                        disabled={!active}
                        aria-label={`${model} ${t("重排")}`}
                        onCheckedChange={(checked) => patchModel(model, {rerank: checked === true})}
                      />
                    </td>
                    <td>
                      <Input
                        type="number"
                        min={1}
                        step={1}
                        value={value.max_input_tokens ?? ""}
                        disabled={!active}
                        aria-label={`${model} ${t("最大输入 token")}`}
                        onChange={(event) =>
                          patchModel(model, {
                            max_input_tokens: parseOptionalPositiveInt(event.target.value),
                          })
                        }
                      />
                    </td>
                    <td>
                      <Select
                        label={`${model} ${t("推理适配器")}`}
                        value={value.adapter ?? UNSET}
                        disabled={!active}
                        options={adapterOptions}
                        onChange={(next) => patchModel(model, {adapter: next === UNSET ? null : next})}
                      />
                    </td>
                    <td>
                      <Select
                        label={`${model} ${t("推理模式")}`}
                        value={value.mode ?? "auto"}
                        disabled={!active}
                        options={modeOptions}
                        onChange={(next) => patchModel(model, {mode: isCapabilityMode(next) ? next : "auto"})}
                      />
                    </td>
                    <td>
                      <Input
                        list={hintId}
                        value={value.effort ?? ""}
                        maxLength={64}
                        disabled={!active}
                        aria-label={`${model} ${t("推理档位")}`}
                        onChange={(event) => patchModel(model, {effort: event.target.value})}
                      />
                      <datalist id={hintId}>
                        {(effortHints[value.adapter ?? ""] ?? []).map((effort) => (
                          <option key={effort} value={effort} />
                        ))}
                      </datalist>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </BasicTable>
        )}
      </div>
    </section>
  );
}
