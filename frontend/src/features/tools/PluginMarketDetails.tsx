import {Descriptions, Drawer, Space, Tag, Typography} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {MarketPlugin} from "../../types";

/** 把插件的 input_schema 摊平成详情页要展示的参数行。 */
function schemaParams(schema: Record<string, unknown> | undefined): {
  name: string;
  type: string;
  required: boolean;
  description: string;
}[] {
  const properties = (schema?.properties ?? {}) as Record<string, unknown>;
  const required = new Set(Array.isArray(schema?.required) ? (schema.required as string[]) : []);
  return Object.entries(properties).map(([name, raw]) => {
    const definition = (raw ?? {}) as {type?: unknown; description?: unknown};
    const type = Array.isArray(definition.type)
      ? definition.type.join(" | ")
      : typeof definition.type === "string"
        ? definition.type
        : "any";
    return {
      name,
      type,
      required: required.has(name),
      description: typeof definition.description === "string" ? definition.description : "",
    };
  });
}

export function PluginMarketDetails({detail, onClose}: {detail: MarketPlugin | null; onClose: () => void}) {
  const {t} = usePreferences();
  const detailParams = detail ? schemaParams(detail.input_schema) : [];

  return (
    <Drawer
      open={detail !== null}
      width={520}
      title={detail ? `${detail.icon ? `${detail.icon} ` : ""}${detail.title}` : ""}
      onClose={onClose}
    >
      {detail ? (
        <div className="plugin-detail">
          <Space size={6} wrap>
            <Tag>v{detail.version}</Tag>
            <Tag color="blue">
              {detail.kind === "skill" ? t("技能") : detail.kind === "hook" ? t("钩子") : t("工具")}
            </Tag>
            {detail.category ? <Tag>{detail.category}</Tag> : null}
            {detail.installed ? <Tag color="success">{t("已装 v{0}", detail.installed_version)}</Tag> : null}
            {detail.installed && detail.upgrade_available ? <Tag color="orange">{t("有新版本")}</Tag> : null}
          </Space>

          {detail.summary ? <p className="plugin-detail-summary">{detail.summary}</p> : null}
          <Typography.Paragraph type="secondary">
            {detail.description || t("（无描述）")}
          </Typography.Paragraph>
          {detail.tags.length > 0 ? (
            <Space size={4} wrap>
              {detail.tags.map((tag) => (
                <Tag key={tag}>{tag}</Tag>
              ))}
            </Space>
          ) : null}

          {detail.kind === "tool" && detail.input_schema ? (
            <>
              <Typography.Title level={5} style={{marginTop: 16}}>
                {t("输入参数")}
              </Typography.Title>
              {detailParams.length === 0 ? (
                <Typography.Text type="secondary">{t("这个工具没有输入参数。")}</Typography.Text>
              ) : (
                <ul className="plugin-detail-params">
                  {detailParams.map((param) => (
                    <li key={param.name}>
                      <code>{param.name}</code>
                      <span className="muted">{param.type}</span>
                      {param.required ? <Tag>{t("必填")}</Tag> : null}
                      {param.description ? (
                        <div className="plugin-detail-hint">{param.description}</div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : null}

          {detail.config_fields.length > 0 ? (
            <>
              <Typography.Title level={5} style={{marginTop: 16}}>
                {t("可配置项（每个 Agent 各自填）")}
              </Typography.Title>
              <ul className="plugin-detail-params">
                {detail.config_fields.map((field) => (
                  <li key={field.name}>
                    <span>{field.label}</span>
                    <span className="muted">{field.type}</span>
                    {field.default !== undefined && field.default !== null ? (
                      <span className="muted">{t("默认：{0}", String(field.default))}</span>
                    ) : null}
                    {field.options?.length ? (
                      <div className="plugin-detail-hint">{field.options.join(" / ")}</div>
                    ) : null}
                  </li>
                ))}
              </ul>
            </>
          ) : null}

          {detail.skills?.length ? (
            <>
              <Typography.Title level={5} style={{marginTop: 16}}>
                {t("带来的技能")}
              </Typography.Title>
              <Space size={4} wrap>
                {(detail.skills ?? []).map((skill) => (
                  <Tag key={skill}>{skill}</Tag>
                ))}
              </Space>
            </>
          ) : null}

          {detail.hooks?.length ? (
            <>
              <Typography.Title level={5} style={{marginTop: 16}}>
                {t("订阅的事件")}
              </Typography.Title>
              <Space size={4} wrap>
                {(detail.hooks ?? []).map((event) => (
                  <Tag key={event}>{event}</Tag>
                ))}
              </Space>
            </>
          ) : null}

          <Typography.Title level={5} style={{marginTop: 16}}>
            {t("属性")}
          </Typography.Title>
          <Descriptions
            items={[
              {key: "author", label: t("作者"), children: detail.author || "-"},
              {
                key: "permissions",
                label: t("权限"),
                children: detail.permissions.length ? detail.permissions.join("、") : "-",
              },
              {key: "readonly", label: t("只读"), children: detail.read_only ? t("是") : t("否")},
              {
                key: "approval",
                label: t("需人工审批"),
                children: detail.requires_approval ? t("是") : t("否"),
              },
              {
                key: "ui",
                label: t("界面"),
                children: detail.ui_entry
                  ? t("插件自带界面")
                  : detail.renderer
                    ? t("内置渲染器：{0}", detail.renderer)
                    : t("默认（JSON）"),
              },
            ]}
          />
        </div>
      ) : null}
    </Drawer>
  );
}
