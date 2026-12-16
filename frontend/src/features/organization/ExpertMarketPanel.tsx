import {useCallback, useEffect, useRef, useState} from "react";
import {Alert, Button, Empty, Popconfirm, Space, Table, Tag, Typography} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {PackagePlus, Upload} from "lucide-react";
import {api, publishExpertPackage} from "../../api";
import type {ExpertPackage} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";

/**
 * 专家市场：发布 / 安装 / 卸载。
 *
 * 包是单个 JSON 文件（只有提示词与技能文本，不含可执行代码）。
 * 卸载只删「没被改过」的资源——被用户改过的会留在原地并列出来。
 */
export function ExpertMarketPanel({
  canPublish,
  onError,
  onInstalled,
}: {
  canPublish: boolean;
  onError: (error: unknown) => void;
  onInstalled: () => void;
}) {
  const {t, language} = usePreferences();
  const [packages, setPackages] = useState<ExpertPackage[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setPackages(await api.expertPackages());
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function publish(file: File) {
    setBusy("publish");
    setNotice("");
    try {
      const result = await publishExpertPackage(file);
      if (result) setNotice(t("已发布 {0} v{1}。", result.name, result.version));
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusy("");
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function installOrUpgrade(item: ExpertPackage) {
    setBusy(item.name);
    try {
      const upgradeVersion = item.installed_version ? item.latest_version : null;
      const result = upgradeVersion
        ? await api.upgradeExpertPackage(item.name, upgradeVersion)
        : await api.installExpertPackage(item.name);
      setNotice(
        t(
          upgradeVersion
            ? "已升级 {0} 至 v{1}：{2} 个 Agent / {3} 个技能。"
            : "已安装 {0} v{1}：{2} 个 Agent / {3} 个技能。",
          result.package,
          result.version,
          result.agents,
          result.skills,
        ),
      );
      await reload();
      onInstalled();
    } catch (error) {
      onError(error);
    } finally {
      setBusy("");
    }
  }

  async function uninstall(item: ExpertPackage) {
    setBusy(item.name);
    try {
      const result = await api.uninstallExpertPackage(item.name);
      setNotice(
        t(
          "已卸载 {0}：删除 {1} 项，保留 {2} 项被改过的资源。",
          result.package,
          result.deleted.length,
          result.skipped.length,
        ),
      );
      await reload();
      onInstalled();
    } catch (error) {
      onError(error);
    } finally {
      setBusy("");
    }
  }

  const columns: TableColumnsType<ExpertPackage> = [
    {
      title: t("专家包"),
      dataIndex: "name",
      key: "name",
      render: (_, item) => (
        <div>
          <b>{item.name}</b>
          {item.signed && (
            <Tag color="success" style={{marginLeft: 8}}>
              {t("已签名")}
            </Tag>
          )}
          <div className="muted">{item.description}</div>
        </div>
      ),
    },
    {title: t("最新版本"), dataIndex: "latest_version", key: "latest_version", width: 110},
    {
      title: t("已安装"),
      dataIndex: "installed_version",
      key: "installed_version",
      width: 110,
      render: (value: string | null) => (value ? <Tag color="processing">v{value}</Tag> : "—"),
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 170,
      render: (value: string) => time(value, language),
    },
    {
      title: "",
      key: "actions",
      width: 170,
      align: "right",
      render: (_, item) =>
        item.installed_version ? (
          <>
            {canPublish && item.latest_version && item.latest_version !== item.installed_version && (
              <Button size="small" loading={busy === item.name} onClick={() => void installOrUpgrade(item)}>
                {t("升级")}
              </Button>
            )}
            <Popconfirm
              title={t("卸载 {0}？", item.name)}
              description={t("只删除没被改过的资源。")}
              onConfirm={() => void uninstall(item)}
            >
              <Button size="small" danger loading={busy === item.name}>
                {t("卸载")}
              </Button>
            </Popconfirm>
          </>
        ) : (
          <Button
            size="small"
            type="primary"
            icon={<PackagePlus size={14} />}
            loading={busy === item.name}
            onClick={() => void installOrUpgrade(item)}
          >
            {t("安装")}
          </Button>
        ),
    },
  ];

  return (
    <div className="expert-market">
      <Typography.Paragraph type="secondary">
        {t("专家包是单个 JSON 文件：只含提示词、技能文本与欢迎语，不含可执行代码。")}
      </Typography.Paragraph>
      {canPublish && (
        <Space style={{marginBottom: 12}}>
          <input
            ref={fileInput}
            type="file"
            accept="application/json,.json"
            hidden
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void publish(file);
            }}
          />
          <Button
            icon={<Upload size={15} />}
            loading={busy === "publish"}
            onClick={() => fileInput.current?.click()}
          >
            {t("发布专家包")}
          </Button>
        </Space>
      )}
      {notice && <Alert type="success" showIcon style={{marginBottom: 12}} message={notice} />}
      <Table<ExpertPackage>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={packages}
        loading={loading}
        pagination={false}
        scroll={{x: 720}}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("市场里还没有专家包。")} />,
        }}
      />
    </div>
  );
}
