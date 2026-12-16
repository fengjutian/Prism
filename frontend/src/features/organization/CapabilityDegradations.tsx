import type {TagColor} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {Alert, Button, Space, Table, Tag, Typography} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {CapabilityStatus} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/** 四态：`degraded` 需要动作，`disabled` 是刻意关闭——混在一起看板会永远红着。 */
const STATUS_LABEL: Record<CapabilityStatus["status"], string> = {
  available: "正常",
  degraded: "降级",
  disabled: "已关闭",
  unknown: "未知",
};
const STATUS_COLOR: Record<CapabilityStatus["status"], TagColor> = {
  available: "success",
  degraded: "warning",
  disabled: "default",
  unknown: "error",
};

/**
 * 能力与降级：部署级能力（依赖、密钥、可选组件）的只读快照。
 *
 * 与运行时配置**分开拉**：配置开关关着不代表能力缺失，一次失败也不该让
 * 另一个区块跟着空白。拿不到就明说「不知道」，不要显示一张空表。
 */
export function CapabilityDegradations() {
  const {t} = usePreferences();
  const [items, setItems] = useState<CapabilityStatus[]>([]);
  const [summary, setSummary] = useState<Record<string, number>>({});
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      const report = await api.degradations();
      setItems(report.capabilities);
      setSummary(report.summary);
    } catch {
      // 读不到就是「不知道」——空表会被读成「一切正常」，那是最坏的误导
      setFailed(true);
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const columns: TableColumnsType<CapabilityStatus> = [
    {
      title: t("能力"),
      key: "label",
      render: (_, item) => (
        <div className="runtime-setting-label">
          <strong>{item.label}</strong>
          <small className="muted">{item.area}</small>
        </div>
      ),
    },
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 90,
      render: (value: CapabilityStatus["status"]) => (
        <Tag color={STATUS_COLOR[value]}>{t(STATUS_LABEL[value] ?? value)}</Tag>
      ),
    },
    {title: t("原因"), dataIndex: "reason", key: "reason", render: (value: string) => value || "—"},
    {
      title: t("恢复方式"),
      dataIndex: "fix",
      key: "fix",
      width: 320,
      render: (value: string) => <Typography.Text code>{value}</Typography.Text>,
    },
    {
      title: t("代码位置"),
      dataIndex: "location",
      key: "location",
      width: 300,
      render: (value: string) => (
        <Typography.Text code type="secondary">
          {value}
        </Typography.Text>
      ),
    },
  ];

  return (
    <section className="capability-degradations">
      <Typography.Title level={5} style={{marginTop: 24}}>
        {t("能力与降级")}
      </Typography.Title>
      <Typography.Paragraph type="secondary">
        {t("部署级能力（依赖、配置）的实时状态。「已关闭」是刻意关闭，不是故障；只有「降级」需要动作。")}
      </Typography.Paragraph>
      {failed ? (
        <Alert
          type="warning"
          showIcon
          message={t("降级状态加载失败")}
          description={t("这不代表所有能力都正常——只是这次没读到。")}
          action={
            <Button size="small" onClick={() => void reload()}>
              {t("重试")}
            </Button>
          }
        />
      ) : (
        <>
          <Space wrap style={{marginBottom: 10}}>
            <Tag color="success">{t("正常 {0}", summary.available ?? 0)}</Tag>
            <Tag color="warning">{t("降级 {0}", summary.degraded ?? 0)}</Tag>
            {summary.disabled ? <Tag>{t("已关闭 {0}", summary.disabled)}</Tag> : null}
            {summary.unknown ? <Tag color="error">{t("未知 {0}", summary.unknown)}</Tag> : null}
            <Button size="small" onClick={() => void reload()} loading={loading}>
              {t("刷新")}
            </Button>
          </Space>
          <Table<CapabilityStatus>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={items}
            pagination={false}
            loading={loading}
            scroll={{x: 980}}
          />
        </>
      )}
    </section>
  );
}
