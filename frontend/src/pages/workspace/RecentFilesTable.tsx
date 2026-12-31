import {Empty, Table} from "@prism/ui";
import {artifactFilename} from "@shared/media/artifactMedia";
import {type LucideIcon, SearchX} from "lucide-react";
import type {ReactNode} from "react";
import {usePreferences} from "../../preferences/Preferences";
import {fileSize} from "../../shared/format";
import type {Artifact} from "../../types";

export function RecentFilesEmpty({
  icon,
  query,
  empty,
  noMatch,
}: {
  icon: LucideIcon;
  query: string;
  empty: string;
  noMatch: string;
}) {
  const searching = Boolean(query.trim());
  const Icon = searching ? SearchX : icon;
  return (
    <div className="ws-files-empty" role="status">
      <Empty image={<Icon size={42} strokeWidth={1.4} />} description={searching ? noMatch : empty} />
    </div>
  );
}

type Props = {
  files: Artifact[];
  icon: LucideIcon;
  actions: (file: Artifact) => ReactNode;
  actionWidth?: number;
};

export function RecentFilesTable({files, icon: Icon, actions, actionWidth = 136}: Props) {
  const {t} = usePreferences();
  return (
    <div className="ws-documents">
      <Table<Artifact>
        rowKey="id"
        dataSource={files}
        pagination={false}
        scroll={{x: 520 + actionWidth}}
        columns={[
          {
            title: t("文件名"),
            dataIndex: "path",
            render: (_, file) => {
              const name = artifactFilename(file.path);
              return (
                <div className="ws-file-name">
                  <Icon size={18} aria-hidden />
                  <strong title={name}>{name}</strong>
                </div>
              );
            },
          },
          {
            title: t("创建时间"),
            dataIndex: "created_at",
            width: 210,
            render: (_, file) => (
              <time dateTime={file.created_at}>{new Date(file.created_at).toLocaleString()}</time>
            ),
          },
          {
            title: t("大小"),
            dataIndex: "size_bytes",
            width: 110,
            align: "right",
            render: (_, file) => fileSize(file.size_bytes),
          },
          {
            title: t("操作"),
            key: "actions",
            width: actionWidth,
            align: "right",
            render: (_, file) => <div className="ws-file-actions">{actions(file)}</div>,
          },
        ]}
      />
    </div>
  );
}
