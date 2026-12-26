import "@prism/ui/style.css";
import "./playground.css";
import {
  Alert,
  Button,
  Card,
  CommandMenu,
  DataTable,
  DatePicker,
  enUS,
  Form,
  FormItem,
  Input,
  MessageBubble,
  Modal,
  PageHeader,
  PromptInput,
  Select,
  SkeletonText,
  Switch,
  Tag,
  TokenUsage,
  Tree,
  UIApp,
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
  const [prompt, setPrompt] = useState("Summarize this workspace");
  const [date, setDate] = useState("");
  return (
    <UiLocaleProvider locale={language === "en" ? enUS : zhCN}>
      <UIApp>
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
                <option value="graphite">Graphite</option>
                <option value="warm">Warm ivory</option>
                <option value="deep-purple">Deep purple</option>
                <option value="high-contrast">High contrast</option>
                <option value="solarized-light">Solarized Light</option>
                <option value="solarized-dark">Solarized Dark</option>
                <option value="nord">Nord</option>
                <option value="dracula">Dracula</option>
                <option value="tokyo-night">Tokyo Night</option>
                <option value="catppuccin-latte">Catppuccin Latte</option>
                <option value="catppuccin-mocha">Catppuccin Mocha</option>
                <option value="forest">Forest</option>
                <option value="emerald">Emerald</option>
                <option value="ocean">Ocean</option>
                <option value="sakura">Sakura</option>
                <option value="terminal">Retro terminal</option>
                <option value="oled">OLED black</option>
                <option value="paper">Paper</option>
                <option value="colorblind-safe">Color vision friendly</option>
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
            <Card title="Composite components">
              <PageHeader title="Agent workspace" description="Production-ready Prism UI building blocks" />
              <Form initialValues={{query: ""}} onSubmit={() => undefined}>
                <FormItem name="query" label="Nested form field" required>
                  <Input />
                </FormItem>
              </Form>
              <DatePicker
                value={date}
                onChange={setDate}
                presets={[{label: "Today", value: new Date().toISOString().slice(0, 10)}]}
              />
              <CommandMenu
                trigger={<Button>Commands</Button>}
                commands={[
                  {key: "refresh", label: "Refresh workspace"},
                  {key: "create", label: "Create agent"},
                ]}
              />
              <Tree
                defaultExpandedKeys={["root"]}
                treeData={[
                  {
                    key: "root",
                    title: "Workspace",
                    children: [
                      {key: "agents", title: "Agents"},
                      {key: "tools", title: "Tools"},
                    ],
                  },
                ]}
              />
            </Card>
            <Card title="AI experience">
              {/* biome-ignore lint/a11y/useValidAriaRole: role is the conversation role prop. */}
              <MessageBubble role="assistant" name="Prism">
                How can I help?
              </MessageBubble>
              <PromptInput value={prompt} onChange={setPrompt} onSubmit={() => setPrompt("")} />
              <TokenUsage used={3200} limit={8192} />
            </Card>
            <Card title="Form">
              <FormItem label="Workspace name" required error={!name ? "Enter a name" : undefined}>
                <Input value={name} onChange={(event) => setName(event.target.value)} />
              </FormItem>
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
                <Switch
                  checked={enabled}
                  onChange={setEnabled}
                  checkedChildren="On"
                  unCheckedChildren="Off"
                />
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
                <DataTable
                  title="Workspace jobs"
                  exportOptions={{format: "csv", filename: "jobs"}}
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
      </UIApp>
    </UiLocaleProvider>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing playground root");
createRoot(root).render(<Playground />);
