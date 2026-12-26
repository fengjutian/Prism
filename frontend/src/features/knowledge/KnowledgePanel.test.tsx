import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import type {KnowledgeBase, KnowledgeDocument, Me} from "../../types";
import {KnowledgePanel} from "./KnowledgePanel";
import {KnowledgeTextEditor} from "./documents/KnowledgeTextEditor";

it("recovers a failed text draft and queues it with the published revision", async () => {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const queued = vi.fn();
  const doc: KnowledgeDocument = {
    id: "doc",
    knowledge_base_id: "kb",
    name: "Policy",
    chunk_count: 1,
    created_at: "2026-01-01T00:00:00Z",
    editable_text: true,
  };
  vi.spyOn(api, "knowledgeDocumentText").mockResolvedValue({
    content: "Published text",
    revision: "revision",
    draft_content: "Recovered draft",
  });
  const update = vi
    .spyOn(api, "updateKnowledgeDocumentText")
    .mockResolvedValue({} as Awaited<ReturnType<typeof api.updateKnowledgeDocumentText>>);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <KnowledgeTextEditor document={doc} onClose={vi.fn()} onQueued={queued} />
        </PreferencesProvider>,
      ),
    );
    expect(document.querySelector("textarea")?.value).toBe("Recovered draft");
    const submit = document.querySelector<HTMLButtonElement>("button[type=submit]");
    await act(async () => {
      submit?.click();
    });
    expect(update).toHaveBeenCalledWith("kb", "doc", "Recovered draft", "revision");
    expect(queued).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("shows when a queued reindex will use existing text instead of the original", async () => {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const created_at = "2026-01-01T00:00:00Z";
  const base: KnowledgeBase = {
    id: "kb",
    name: "运维",
    description: "",
    embedding_model: "local-hash-v1",
    chunk_count: 1,
    created_at,
  };
  const doc: KnowledgeDocument = {
    id: "doc",
    knowledge_base_id: base.id,
    name: "a.txt",
    chunk_count: 1,
    created_at,
    index_status: "ready",
  };
  vi.spyOn(api, "knowledgeBases").mockResolvedValue({items: [base], total: 1, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeDocuments").mockResolvedValue({items: [doc], total: 1, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeFolders").mockResolvedValue([]);
  const job = {
    id: "job",
    knowledge_base_id: base.id,
    document_id: doc.id,
    filename: doc.name,
    status: "pending",
    error: "",
    chunk_count: 0,
    attempts: 0,
    input_source: "existing_text" as const,
    created_at,
  };
  const reindex = vi.spyOn(api, "reindexKnowledgeDocument").mockResolvedValue(job);
  const history = vi.spyOn(api, "knowledgeIndexJobs").mockResolvedValue({
    items: [{...job, status: "succeeded"}],
    total: 1,
    limit: 20,
    offset: 0,
  });
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <KnowledgePanel
              me={{permissions: ["write:agents"]} as Me}
              initialFocus={{base, document: doc, excerpt: ""}}
              onError={vi.fn()}
            />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    const button = document.querySelector<HTMLButtonElement>('button[aria-label="重建索引"]');
    expect(button).not.toBeNull();
    await act(async () => button?.click());
    expect(reindex).toHaveBeenCalledWith(base.id, doc.id);
    expect(
      [...document.querySelectorAll('[role="status"]')].map((item) => item.textContent).join(" "),
    ).toContain("将用现有文本重建索引");
    const details = [...document.querySelectorAll("details")].find(
      (item) => item.querySelector("summary")?.textContent === "索引任务历史",
    );
    expect(details).toBeDefined();
    await act(async () => {
      if (!details) return;
      details.open = true;
      details.dispatchEvent(new Event("toggle"));
    });
    expect(history).toHaveBeenCalledWith(base.id, 0, 20);
    expect(details?.textContent).toContain("成功 · 现有文本");
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("shows only the selected section in the drawer", async () => {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const created_at = "2026-01-01T00:00:00Z";
  const base: KnowledgeBase = {
    id: "kb",
    name: "wiki",
    description: "",
    embedding_model: "local-hash-v1",
    chunk_count: 1,
    created_at,
  };
  const doc: KnowledgeDocument = {
    id: "doc",
    knowledge_base_id: base.id,
    name: "a.txt",
    chunk_count: 1,
    created_at,
    index_status: "ready",
  };
  vi.spyOn(api, "knowledgeBases").mockResolvedValue({items: [base], total: 1, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeDocuments").mockResolvedValue({items: [doc], total: 1, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeFolders").mockResolvedValue([]);
  vi.spyOn(api, "knowledgeGraphStatus").mockResolvedValue({
    job: null,
    stats: {
      built: false,
      documents_total: 1,
      documents_ready: 1,
      documents_pending: 0,
      documents_failed: 0,
      entities: 0,
      relations: 0,
    },
  });
  vi.spyOn(api, "knowledgeGraphCommunities").mockResolvedValue([]);
  vi.spyOn(api, "knowledgeGraphAliases").mockResolvedValue([]);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <KnowledgePanel
              me={{permissions: ["write:agents"]} as Me}
              initialFocus={null}
              onError={vi.fn()}
            />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    const button = document.querySelector<HTMLButtonElement>("button.knowledge-open-graph");
    expect(button).not.toBeNull();
    await act(async () => {
      button?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(document.querySelector(".knowledge-drawer-content")).not.toBeNull();
    expect(document.querySelector('section[aria-label="知识图谱"]')).not.toBeNull();
    expect(document.querySelector(".knowledge-document-table")).toBeNull();
    const documentsButton = document.querySelector<HTMLButtonElement>("button.knowledge-open-documents");
    expect(documentsButton).not.toBeNull();
    await act(async () => {
      documentsButton?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(document.querySelector(".knowledge-document-table")).not.toBeNull();
    expect(document.querySelector('section[aria-label="知识图谱"]')).toBeNull();
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("previews imports and retries only the files that did not submit", async () => {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const base: KnowledgeBase = {
    id: "kb",
    name: "运维",
    description: "",
    embedding_model: "local-hash-v1",
    chunk_count: 0,
    created_at: "2026-01-01T00:00:00Z",
  };
  const doc: KnowledgeDocument = {
    id: "doc",
    knowledge_base_id: "kb",
    name: "a.txt",
    chunk_count: 0,
    created_at: base.created_at,
    index_status: "pending",
  };
  const basePage = vi
    .spyOn(api, "knowledgeBases")
    .mockResolvedValue({items: [], total: 0, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeDocuments").mockResolvedValue({items: [], total: 0, limit: 50, offset: 0});
  vi.spyOn(api, "knowledgeFolders").mockResolvedValue([]);
  const create = vi.spyOn(api, "createKnowledgeBase").mockImplementation(async () => {
    basePage.mockResolvedValue({items: [base], total: 1, limit: 50, offset: 0});
    return base;
  });
  const upload = vi
    .spyOn(api, "uploadKnowledgeDocument")
    .mockResolvedValueOnce(doc)
    .mockRejectedValueOnce(new Error("上传失败"))
    .mockResolvedValueOnce(doc);
  const button = (label: string) =>
    [...document.querySelectorAll("button")].find((item) => item.textContent?.trim() === label)!;
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <KnowledgePanel
              me={{permissions: ["write:agents"]} as Me}
              onError={vi.fn()}
              initialFocus={null}
            />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    await act(async () => {
      button("新建知识库").click();
    });
    const name = document.querySelector<HTMLInputElement>(".ui-dialog-form input[required]")!;
    const chooser = document.querySelector<HTMLInputElement>('.ui-dialog-form input[type="file"]')!;
    const first = new File(["a"], "a.txt");
    const second = new File(["b"], "b.txt");
    const removed = new File(["c"], "c.txt");
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "运维");
      name.dispatchEvent(new Event("input", {bubbles: true}));
      Object.defineProperty(chooser, "files", {value: [first, second, removed]});
      chooser.dispatchEvent(new Event("change", {bubbles: true}));
    });
    expect(document.querySelector(".knowledge-source-preview")?.textContent).toContain("c.txt");
    await act(async () => {
      const row = [...document.querySelectorAll(".knowledge-source-preview li")].find((item) =>
        item.textContent?.includes("c.txt"),
      );
      row?.querySelector("button")?.click();
    });
    await act(async () => {
      button("创建并导入").click();
    });
    expect(create).toHaveBeenCalledTimes(1);
    expect(upload.mock.calls.map(([, file]) => file.name)).toEqual(["a.txt", "b.txt"]);
    expect(document.querySelector(".knowledge-import-summary")?.textContent).toContain("b.txt");
    await act(async () => {
      button("重试失败项").click();
    });
    expect(upload.mock.calls.map(([, file]) => file.name)).toEqual(["a.txt", "b.txt", "b.txt"]);
    expect(create).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
