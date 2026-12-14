import "@prism/ui/style.css";
import "./playground.css";
import {
  Alert,
  Button,
  Card,
  enUS,
  Field,
  Input,
  Modal,
  Select,
  SkeletonText,
  Switch,
  Table,
  Tag,
  UiLocaleProvider,
  zhCN,
} from "@prism/ui";
import {useState} from "react";
import {createRoot} from "react-dom/client";

const rows = [
  {id: "1", name: "Workspace index", status: "Ready"},
  {id: "2", name: "Document sync", status: "Pending"},
];

function Playground() {
  const [theme, setTheme] = useState("light");
  const [language, setLanguage] = useState("en");
  const [name, setName] = useState("");
  const [role, setRole] = useState("reader");
  const [enabled, setEnabled] = useState(false);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  return (
    <UiLocaleProvider locale={language === "en" ? enUS : zhCN}>
      <main>
        <header>
          <h1>Prism UI playground</h1>
          <label>
            Theme{" "}
            <select
              value={theme}
              onChange={(event) => {
                const next = event.target.value;
                document.documentElement.dataset.theme = next;
                document.documentElement.dataset.scheme = next === "light" ? "light" : "dark";
                setTheme(next);
              }}
            >
              <option value="light">Light</option>
              <option value="dark">Dark</option>
              <option value="midnight">Midnight</option>
            </select>
          </label>
          <label>
            Component language{" "}
            <select value={language} onChange={(event) => setLanguage(event.target.value)}>
              <option value="en">English</option>
              <option value="zh">简体中文</option>
            </select>
          </label>
        </header>
        <div className="examples">
          <Card title="Form">
            <Field label="Workspace name" required error={!name ? "Enter a name" : undefined}>
              <Input value={name} onChange={(event) => setName(event.target.value)} />
            </Field>
            <Select
              aria-label="Role"
              value={role}
              onChange={setRole}
              options={[
                {value: "reader", label: "Reader"},
                {value: "editor", label: "Editor"},
              ]}
            />
            <div className="actions">
              <span>Notifications</span>
              <Switch checked={enabled} onChange={setEnabled} checkedChildren="On" unCheckedChildren="Off" />
              <Button type="primary" onClick={() => setOpen(true)}>
                Review settings
              </Button>
              <Button disabled>Unavailable</Button>
            </div>
          </Card>
          <Card title="Data and feedback">
            <Alert type="info" message="Sort the table by name or preview its loading state." />
            <div className="actions">
              <Button onClick={() => setLoading(!loading)}>Toggle loading</Button>
            </div>
            {loading ? (
              <SkeletonText lines={3} />
            ) : (
              <Table
                rowKey="id"
                dataSource={rows}
                pagination={false}
                columns={[
                  {title: "Name", dataIndex: "name", sorter: true},
                  {
                    title: "Status",
                    dataIndex: "status",
                    render: (_, row) => (
                      <Tag color={row.status === "Ready" ? "success" : "warning"}>{row.status}</Tag>
                    ),
                  },
                ]}
              />
            )}
          </Card>
        </div>
        <Modal
          open={open}
          title="Review settings"
          onCancel={() => setOpen(false)}
          onOk={() => setOpen(false)}
        >
          Workspace: {name || "Untitled"} · Role: {role}
        </Modal>
      </main>
    </UiLocaleProvider>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing playground root");
createRoot(root).render(<Playground />);
