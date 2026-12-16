import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, describe, expect, it, vi} from "vitest";
import axe from "axe-core";
import {DataTable} from "./data/dataTable";
import {Tree} from "./data/tree";
import {Form, FormItem} from "./form/form";
import {Input} from "./form/input";
import {MessageBubble, PromptInput, ToolCallCard} from "./ai/components";
import {CommandMenu} from "./overlay/popover";

let root: Root | null = null;
async function mount(node: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(node));
  return container;
}
afterEach(async () => {
  await act(async () => root?.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("extended Prism UI components", () => {
  it("DataTable renders its toolbar and rows", async () => {
    const container = await mount(
      <DataTable
        title="Agents"
        rowKey="id"
        dataSource={[{id: "1", name: "Ada"}]}
        columns={[{title: "Name", dataIndex: "name"}]}
      />,
    );
    expect(container.textContent).toContain("Agents");
    expect(container.textContent).toContain("Ada");
    expect(container.querySelector('input[placeholder="Search"]')).not.toBeNull();
  });

  it("Form blocks invalid submission and exposes the field error", async () => {
    const submit = vi.fn();
    const container = await mount(
      <Form initialValues={{name: ""}} validate={() => ({name: "Required"})} onSubmit={submit}>
        <FormItem name="name" label="Name">
          <Input />
        </FormItem>
        <button type="submit">Save</button>
      </Form>,
    );
    await act(async () => container.querySelector("form")?.requestSubmit());
    expect(submit).not.toHaveBeenCalled();
    expect(container.textContent).toContain("Required");
  });

  it("Tree expands nested nodes", async () => {
    const container = await mount(
      <Tree treeData={[{key: "root", title: "Root", children: [{key: "child", title: "Child"}]}]} />,
    );
    expect(container.textContent).not.toContain("Child");
    await act(async () => (container.querySelector(".ui-tree-toggle") as HTMLButtonElement).click());
    expect(container.textContent).toContain("Child");
  });

  it("PromptInput submits on Enter", async () => {
    const submit = vi.fn();
    const container = await mount(<PromptInput value="Hello" onChange={() => {}} onSubmit={submit} />);
    await act(async () =>
      container
        .querySelector("textarea")
        ?.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})),
    );
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("AI presentation components expose their content", async () => {
    const container = await mount(
      <>
        {/* biome-ignore lint/a11y/useValidAriaRole: role is the component's conversation role, not a DOM ARIA role. */}
        <MessageBubble role="assistant">Answer</MessageBubble>
        <ToolCallCard name="search" status="success" output="Done" />
      </>,
    );
    expect(container.textContent).toContain("Answer");
    expect(container.textContent).toContain("search");
    expect(container.textContent).toContain("Done");
  });

  it("CommandMenu supports arrow-key focus movement", async () => {
    const container = await mount(
      <CommandMenu
        commands={[
          {key: "one", label: "One"},
          {key: "two", label: "Two"},
        ]}
      />,
    );
    const dialog = document.querySelector<HTMLElement>(".ui-command-dialog");
    expect(dialog).not.toBeNull();
    expect(container.querySelector(".ui-command-menu")).toBeNull();
    const first = dialog?.querySelector<HTMLButtonElement>(".ui-command-item");
    first?.focus();
    await act(async () =>
      first?.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true})),
    );
    expect(document.activeElement?.textContent).toContain("Two");
  });

  it("passes an axe-core scan for the composite surface", async () => {
    const container = await mount(
      <main>
        <DataTable
          title="Agents"
          rowKey="id"
          dataSource={[{id: "1", name: "Ada"}]}
          columns={[{title: "Name", dataIndex: "name"}]}
        />
        <Tree treeData={[{key: "root", title: "Root"}]} />
      </main>,
    );
    const result = await axe.run(container, {
      rules: {region: {enabled: false}, "color-contrast": {enabled: false}},
    });
    expect(result.violations).toEqual([]);
  });
});
