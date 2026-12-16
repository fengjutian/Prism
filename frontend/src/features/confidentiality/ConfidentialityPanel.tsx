import type {TagColor} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Field,
  Input,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {
  ConfidentialitySettings,
  EgressDestination,
  FlowReport,
  FlowReportDestination,
  FlowReportLevel,
  SensitivityLevel,
  SensitivityLevelInfo,
} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {RetentionCard} from "./RetentionCard";

/** 级别 → 颜色。L3/L4 用告警色：它们在界面上要一眼能看见。 */
export function sensitivityColor(level?: SensitivityLevel): TagColor {
  return level === "L4" ? "error" : level === "L3" ? "warning" : level === "L2" ? "blue" : "default";
}

const SOURCE_LABEL: Record<string, string> = {
  env: "环境变量（优先级最高）",
  tenant: "租户配置",
  default: "默认值",
};

/**
 * 数据分级配置：开关、默认级别、级别定义与外发矩阵。
 *
 * 这里**只读外发矩阵**：它来自进程级环境变量 `DATA_EGRESS_ALLOWLIST`，
 * 决定的是「这台机器能把数据发到哪」，不是某个租户能改的东西。
 * 界面上给出当前生效的规则，避免运维只能靠猜。
 */
export function ConfidentialityPanel({
  canManage,
  onError,
}: {
  canManage: boolean;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [settings, setSettings] = useState<ConfidentialitySettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [defaultLevel, setDefaultLevel] = useState<SensitivityLevel>("L1");
  const [l4Download, setL4Download] = useState(false);
  const [report, setReport] = useState<FlowReport | null>(null);
  const [reportDays, setReportDays] = useState(30);
  const [sampleName, setSampleName] = useState("");
  const [sampleText, setSampleText] = useState("");
  const [suggesting, setSuggesting] = useState(false);
  const [suggestion, setSuggestion] = useState<Awaited<ReturnType<typeof api.suggestSensitivity>> | null>(
    null,
  );

  async function suggestSample() {
    setSuggestion(null);
    setSuggesting(true);
    try {
      setSuggestion(await api.suggestSensitivity(sampleName.trim(), sampleText));
    } catch (error) {
      onError(error);
    } finally {
      setSuggesting(false);
    }
  }

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.confidentialitySettings();
      setSettings(data);
      setEnabled(data.enabled);
      setDefaultLevel(data.default_sensitivity);
      setL4Download(data.l4_download_enabled);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    void (async () => {
      try {
        setReport(await api.confidentialityFlowReport(reportDays));
      } catch (error) {
        onError(error);
      }
    })();
  }, [reportDays, onError]);

  async function save() {
    if (!canManage) return;
    setSaving(true);
    try {
      const data = await api.updateConfidentialitySettings({
        enabled,
        default_sensitivity: defaultLevel,
        l4_download_enabled: l4Download,
      });
      setSettings(data);
      message.success(t("分级配置已保存，立即生效。"));
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  const levelColumns: TableColumnsType<SensitivityLevelInfo> = [
    {
      title: t("级别"),
      dataIndex: "code",
      key: "code",
      width: 90,
      render: (value: SensitivityLevel) => <Tag color={sensitivityColor(value)}>{value}</Tag>,
    },
    {title: t("名称"), dataIndex: "name", key: "name", width: 120},
    {
      title: t("优先级"),
      dataIndex: "rank",
      key: "rank",
      width: 90,
      render: (value: number) => <span className="muted">{value}</span>,
    },
  ];

  const egressColumns: TableColumnsType<EgressDestination> = [
    {
      title: t("目的地"),
      dataIndex: "target",
      key: "target",
      render: (value: string) => <Typography.Text code>{value}</Typography.Text>,
    },
    {
      title: t("允许的最严级别"),
      dataIndex: "max_sensitivity",
      key: "max_sensitivity",
      width: 160,
      render: (value: SensitivityLevel) => <Tag color={sensitivityColor(value)}>{value}</Tag>,
    },
  ];

  return (
    <div className="workspace-page confidentiality-page">
      <div className="confidentiality-notices">
        <Alert
          type="info"
          showIcon
          message={t(
            "默认关闭。关闭时所有数据按 L1 处理，行为与未引入分级时完全一致；打开后，级别参与外发、授权与审计判定。",
          )}
        />

        {settings &&
          (settings.sources.sensitivity_enabled === "env" ||
            settings.sources.default_sensitivity === "env") && (
            <Alert
              type="warning"
              showIcon
              message={t(
                "有配置被环境变量钉死：环境变量优先级最高，页面上的修改不会生效。请改 .env 后重启。",
              )}
            />
          )}
      </div>
      <Tabs
        className="workspace-tabs"
        defaultActiveKey="classification"
        items={[
          {
            key: "classification",
            label: t("分级设置"),
            children: (
              <div className="workspace-tabs-pane">
                <Card
                  size="small"
                  title={t("总开关与默认级别")}
                  extra={
                    <Button type="primary" loading={saving} disabled={!canManage} onClick={() => void save()}>
                      {t("保存")}
                    </Button>
                  }
                >
                  <div className="ui-dialog-form">
                    <Field
                      label={t("启用数据分级")}
                      extra={
                        <small className="muted">
                          {t("开启后，未显式打标的资源按下面的默认级别处理（不是「不限制」）。")}
                        </small>
                      }
                    >
                      <Space>
                        <Switch
                          checked={enabled}
                          disabled={!canManage}
                          onChange={setEnabled}
                          checkedChildren={t("开")}
                          unCheckedChildren={t("关")}
                        />
                        <span className="muted">
                          {t(
                            "生效来源：{0}",
                            SOURCE_LABEL[settings?.sources.sensitivity_enabled ?? "default"],
                          )}
                        </span>
                      </Space>
                    </Field>
                    <Field
                      label={t("默认级别")}
                      extra={<small className="muted">{t("没有显式打标的资源按这个级别处理。")}</small>}
                    >
                      <Space>
                        <Select
                          style={{width: 180}}
                          value={defaultLevel}
                          disabled={!canManage}
                          onChange={(value) => setDefaultLevel(value as SensitivityLevel)}
                          options={(settings?.levels ?? []).map((item) => ({
                            value: item.code,
                            label: `${item.code} · ${item.name}`,
                          }))}
                        />
                        <span className="muted">
                          {t(
                            "生效来源：{0}",
                            SOURCE_LABEL[settings?.sources.default_sensitivity ?? "default"],
                          )}
                        </span>
                      </Space>
                    </Field>
                    <Field
                      label={t("允许下载绝密（L4）产物")}
                      extra={
                        <small className="muted">
                          {t(
                            "默认关闭：绝密数据一旦落到本地，平台的水印、审计与撤销共享都会失效。平台内预览不受影响。",
                          )}
                        </small>
                      }
                    >
                      <Space>
                        <Switch
                          checked={l4Download}
                          disabled={!canManage}
                          onChange={setL4Download}
                          checkedChildren={t("开")}
                          unCheckedChildren={t("关")}
                        />
                        <span className="muted">
                          {t(
                            "生效来源：{0}",
                            SOURCE_LABEL[settings?.sources.sensitivity_l4_download ?? "default"],
                          )}
                        </span>
                      </Space>
                    </Field>{" "}
                    {!canManage && (
                      <Alert
                        type="info"
                        showIcon
                        message={t("当前角色只能查看；修改需要 write:policy 权限。")}
                      />
                    )}
                  </div>
                </Card>

                <Card size="small" title={t("级别定义")} style={{marginTop: 12}}>
                  <Typography.Paragraph type="secondary">
                    {t(
                      "固定四级有序枚举。级别必须能比较、能排序，因此不允许租户增删；租户可配的是默认级别与目的地矩阵。",
                    )}
                  </Typography.Paragraph>
                  <Table<SensitivityLevelInfo>
                    rowKey="code"
                    size="small"
                    columns={levelColumns}
                    dataSource={settings?.levels ?? []}
                    loading={loading}
                    pagination={false}
                  />
                </Card>
              </div>
            ),
          },
          {
            key: "egress",
            label: t("外发控制"),
            children: (
              <div className="workspace-tabs-pane">
                <Card size="small" title={t("外发目的地矩阵")} style={{marginTop: 12}}>
                  <Typography.Paragraph type="secondary">
                    {t(
                      "来自进程级配置 DATA_EGRESS_ALLOWLIST，按「目的地 × 级别」判定；这里只读。字符串条目等价于不限级别（兼容旧配置）。",
                    )}
                  </Typography.Paragraph>
                  <Table<EgressDestination>
                    rowKey="target"
                    size="small"
                    columns={egressColumns}
                    dataSource={settings?.egress ?? []}
                    pagination={false}
                    locale={{
                      emptyText: (
                        <Empty
                          image={Empty.PRESENTED_IMAGE_SIMPLE}
                          description={t(
                            "没有配置外发目的地：开启 DATA_EGRESS_ENABLED 后，所有外发都会被拒绝。",
                          )}
                        />
                      ),
                    }}
                  />
                </Card>
              </div>
            ),
          },
          {
            key: "suggestion",
            label: t("分级试跑"),
            disabled: !canManage,
            children: (
              <div className="workspace-tabs-pane">
                {canManage && (
                  <Card size="small" title={t("分级建议试跑")} style={{marginTop: 12}}>
                    <p>
                      {t(
                        "请使用脱敏样本。启用 LLM 分类时，文件名和正文片段会发给配置的模型服务。建议仅供人工确认。",
                      )}
                    </p>
                    <Field label={t("样本文件名")}>
                      <Input
                        value={sampleName}
                        disabled={suggesting}
                        onChange={(event) => {
                          setSampleName(event.target.value);
                          setSuggestion(null);
                        }}
                      />
                    </Field>
                    <Field label={t("样本正文")}>
                      <Input.TextArea
                        rows={4}
                        maxLength={4000}
                        value={sampleText}
                        disabled={suggesting}
                        onChange={(event) => {
                          setSampleText(event.target.value);
                          setSuggestion(null);
                        }}
                      />
                    </Field>
                    <Button
                      loading={suggesting}
                      disabled={!sampleName.trim() && !sampleText.trim()}
                      onClick={() => void suggestSample()}
                    >
                      {t("获取分级建议")}
                    </Button>
                    {suggestion && (
                      <div role="status">
                        <Tag color={sensitivityColor(suggestion.level)}>{suggestion.level}</Tag>
                        {suggestion.reasons.join(" · ")}
                      </div>
                    )}
                  </Card>
                )}
              </div>
            ),
          },
          {
            key: "retention",
            label: t("数据留存"),
            children: (
              <div className="workspace-tabs-pane">
                <RetentionCard canManage={canManage} onError={onError} />
              </div>
            ),
          },
          {
            key: "flow-report",
            label: t("流向报告"),
            children: (
              <div className="workspace-tabs-pane">
                <Card
                  size="small"
                  title={t("数据流向（最近 {0} 天）", reportDays)}
                  style={{marginTop: 12}}
                  extra={
                    <Select
                      style={{width: 120}}
                      value={reportDays}
                      onChange={(value) => setReportDays(Number(value))}
                      options={[
                        {value: 7, label: t("7 天")},
                        {value: 30, label: t("30 天")},
                        {value: 90, label: t("90 天")},
                      ]}
                    />
                  }
                >
                  <Typography.Paragraph type="secondary">
                    {t("按级别聚合外发与下载。拒绝 = 在请求发出前被拦下；只统计已分级事件。报表不含内容。")}
                  </Typography.Paragraph>
                  <Space size={24} wrap style={{marginBottom: 12}}>
                    <span>
                      {t("放行")}：<Typography.Text strong>{report?.totals.allow ?? 0}</Typography.Text>
                    </span>
                    <span>
                      {t("拒绝")}：<Typography.Text strong>{report?.totals.deny ?? 0}</Typography.Text>
                    </span>
                  </Space>
                  <Table<FlowReportLevel>
                    rowKey="level"
                    size="small"
                    pagination={false}
                    dataSource={report?.by_level ?? []}
                    columns={[
                      {
                        title: t("级别"),
                        dataIndex: "level",
                        key: "level",
                        width: 90,
                        render: (value: SensitivityLevel) => (
                          <Tag color={sensitivityColor(value)}>{value}</Tag>
                        ),
                      },
                      {title: t("放行"), dataIndex: "allow", key: "allow", width: 100},
                      {title: t("拒绝"), dataIndex: "deny", key: "deny", width: 100},
                    ]}
                  />
                  <Typography.Paragraph type="secondary" style={{marginTop: 12}}>
                    {t("按目的地（只统计外发；映射不到当前白名单的显示为「已移除」）。")}
                  </Typography.Paragraph>
                  <Table<FlowReportDestination>
                    rowKey="target"
                    size="small"
                    pagination={false}
                    dataSource={report?.by_destination ?? []}
                    columns={[
                      {
                        title: t("目的地"),
                        dataIndex: "target",
                        key: "target",
                        render: (value: string | null) =>
                          value ? (
                            <Typography.Text code>{value}</Typography.Text>
                          ) : (
                            <Typography.Text type="secondary">{t("已移除")}</Typography.Text>
                          ),
                      },
                      {title: t("放行"), dataIndex: "allow", key: "allow", width: 100},
                      {title: t("拒绝"), dataIndex: "deny", key: "deny", width: 100},
                    ]}
                  />
                </Card>
              </div>
            ),
          },
        ]}
      />
    </div>
  );
}
