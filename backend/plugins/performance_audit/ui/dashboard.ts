import type * as ReactTypes from "react";

interface DashboardHost {
	React: typeof ReactTypes;
	request<T>(path: string): Promise<T>;
}

interface Repository {
	id: string;
	name: string;
	path: string;
	is_repo: boolean;
}

interface Commit {
	hash: string;
	short: string;
	subject: string;
}

type Category = keyof typeof categories;
type Rule = keyof typeof rules;
type Option = [value: string, label: string];

interface Finding {
	rule: Rule;
	category: Category;
	priority: "P1" | "P2" | "P3";
	path: string;
	line: number;
}

interface Audit {
	revision: string;
	stack: string[];
	scanned: number;
	skipped: number;
	tree_truncated: boolean;
	counts: Partial<Record<Category, number>>;
	findings: Finding[];
	evidence: "static";
}

interface Comparison {
	current: Audit;
	baseline: Audit | null;
}

// Self-contained ESM for the Prism v3 app host. No external scripts or repository code.
const categories = {
	queries: ["重复查询", "Repeated queries"],
	indexes: ["索引与分页", "Indexes & paging"],
	concurrency: ["并发与异步", "Concurrency"],
	cache: ["缓存策略", "Caching"],
	render: ["重复渲染", "Rendering"],
	bundle: ["资源体积", "Bundle size"],
	payload: ["接口载荷", "API payload"],
	lazy: ["按需加载", "Lazy loading"],
	resources: ["系统资源", "Resources"],
} as const;
const categoryEntries = Object.entries(categories) as [
	Category,
	readonly [string, string],
][];
const rules = {
	query_loop: [
		"循环内调用数据库。记录 SQL 次数，确认后考虑批量读取。",
		"Database call in loop. Count SQL calls before batching.",
	],
	deep_offset: [
		"深分页。用 EXPLAIN 核对排序和扫描行数。",
		"Deep offset. Check sorting and rows scanned with EXPLAIN.",
	],
	blocking_async: [
		"异步函数内有同步等待。测量事件循环延迟。",
		"Synchronous wait in async code. Measure event loop lag.",
	],
	serial_await: [
		"循环逐项等待。确认依赖关系后评估有界并发。",
		"Sequential await. Check dependencies before limiting concurrency.",
	],
	no_store: [
		"禁止缓存。核对数据敏感性和重复请求频率。",
		"Caching disabled. Check sensitivity and request frequency.",
	],
	inline_context: [
		"Context 使用内联对象。用 Profiler 检查消费者渲染。",
		"Inline context value. Profile consumer renders.",
	],
	barrel_import: [
		"整包命名空间导入。核对生产包实际保留的代码。",
		"Namespace import. Inspect retained production code.",
	],
	unbounded_all: [
		"查询直接取全量。核对结果规模、关联条件与响应大小。",
		"Query collects all rows. Verify filters, cardinality and response size.",
	],
	eager_editor: [
		"静态导入大型依赖。核对首屏请求和路由分包。",
		"Static heavy dependency. Check initial requests and route splitting.",
	],
	client_loop: [
		"循环内构造 HTTP 客户端。检查连接复用和凭据隔离。",
		"HTTP client in loop. Check connection reuse and credential isolation.",
	],
} as const;
const css = `
.pa-root{max-width:1150px;margin:auto;padding:4px 4px 32px;font:inherit;color:inherit;--pa-line:color-mix(in srgb,currentColor 17%,transparent);--pa-accent:var(--color-primary,#00867e)}
.pa-root h2,.pa-root h3,.pa-root p{margin:0}.pa-root h2{font-size:21px}.pa-root h3{font-size:16px}
.pa-root .pa-muted{opacity:.76;font-size:14px;line-height:1.6}.pa-root .pa-row{display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin:16px 0}
.pa-root .pa-box{border:1px solid var(--pa-line);border-radius:12px;padding:16px;margin:18px 0}
.pa-root label{display:grid;gap:6px;flex:1;min-width:145px;font-size:14px}
.pa-root button,.pa-root select{color:inherit;background:transparent;border:1px solid var(--pa-line);border-radius:8px;font:inherit;padding:9px 12px;cursor:pointer;max-width:100%;min-width:0}
.pa-root option{color:CanvasText;background:Canvas}.pa-root button:disabled{opacity:.55;cursor:default}
.pa-root button:hover,.pa-root button[aria-pressed=true]{border-color:var(--pa-accent);background:color-mix(in srgb,var(--pa-accent) 9%,transparent)}
.pa-root button.pa-primary{background:#00766f;color:white;font-weight:600}
.pa-root .pa-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:14px 0}
.pa-root .pa-grid button{display:flex;align-items:center;justify-content:space-between;gap:8px;text-align:left;padding:14px;flex-wrap:wrap}
.pa-root strong{font-size:19px;font-variant-numeric:tabular-nums}
@media(max-width:700px){.pa-root .pa-grid{grid-template-columns:1fr}}
.pa-root .pa-item{border-top:1px solid var(--pa-line);padding:14px 0;line-height:1.6;overflow-wrap:anywhere}
.pa-root .pa-tag{display:inline-block;border-radius:5px;padding:1px 7px;background:color-mix(in srgb,var(--pa-accent) 12%,transparent);margin-right:8px;font-size:13px}
.pa-root .pa-error{color:#b55e17}.pa-root code{font-size:13px;overflow-wrap:anywhere}
`;
const total = (r: Audit) => Object.values(r.counts).reduce((a, b) => a + b, 0);
function download(name: string, data: string) {
	const a = document.createElement("a");
	a.href = URL.createObjectURL(
		new Blob([data], { type: "text/markdown;charset=utf-8" }),
	);
	a.download = name;
	a.click();
	setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export default function Dashboard({ React, request }: DashboardHost) {
	const { createElement: h, useState, useEffect } = React;
	const en = document.documentElement.lang.startsWith("en");
	const t = (zh: string, english: string) => (en ? english : zh);
	const localized = (label: readonly [string, string]) => label[en ? 1 : 0];
	const [repos, setRepos] = useState<Repository[]>([]);
	const [repo, setRepo] = useState("");
	const [commits, setCommits] = useState<Commit[]>([]);
	const [rev, setRev] = useState("HEAD");
	const [base, setBase] = useState("");
	const [result, setResult] = useState<Comparison | null>(null);
	const [category, setCategory] = useState<Category | "">("");
	const [error, setError] = useState("");
	const [busy, setBusy] = useState(true);
	const [refresh, setRefresh] = useState(0);
	const [logError, setLogError] = useState(false);
	// Duplicate repository names receive a display suffix that is not a Git path.
	const selected = repos.find((item) => item.id === repo);
	const target =
		selected?.name && selected.name !== repo ? selected.path : repo;
	const empty = t(
		"请先在仓库页面配置允许访问的 Git 仓库，再刷新。",
		"Configure an allowed Git repository on the repository page, then refresh.",
	);
	useEffect(() => {
		let active = true;
		setBusy(true);
		setError("");
		setRepo("");
		setRepos([]);
		setResult(null);
		setRev("HEAD");
		setBase("");
		request<{ repositories: Repository[] }>("/git/repositories")
			.then((data) => {
				if (!active) return;
				const list = data.repositories.filter((r) => r.is_repo);
				setRepos(list);
				setRepo(list[0]?.id || "");
				if (!list.length) setError(empty);
			})
			.catch((e: unknown) => {
				if (!active) return;
				setError(
					e instanceof Error && "status" in e && e.status === 422
						? empty
						: e instanceof Error
							? e.message
							: String(e),
				);
			})
			.finally(() => {
				if (active) setBusy(false);
			});
		return () => {
			active = false;
		};
	}, [refresh, request, empty]);
	useEffect(() => {
		let active = true;
		setCommits([]);
		setLogError(false);
		if (target)
			request<{ commits: Commit[] }>(
				"/git/log?repo=" + encodeURIComponent(target) + "&limit=30",
			)
				.then((data) => {
					if (active) setCommits(data.commits);
				})
				.catch(() => {
					if (active) setLogError(true);
				});
		return () => {
			active = false;
		};
	}, [target, request]);
	async function run() {
		setBusy(true);
		setError("");
		setCategory("");
		setResult(null);
		const scan = (revision: string) =>
			request<Audit>(
				"/git/performance-audit?" +
					new URLSearchParams({ repo: target, revision }),
			);
		try {
			const current = await scan(rev);
			const baseline = base
				? base === current.revision
					? current
					: await scan(base)
				: null;
			setResult({ current, baseline });
		} catch (e) {
			setError(
				e instanceof Error && "status" in e && e.status === 404
					? t(
							"找不到仓库或分析接口。请刷新仓库列表，并确认后端已升级并重启。",
							"Repository or audit endpoint not found. Refresh the list and check the server version.",
						)
					: e instanceof Error
						? e.message
						: String(e),
			);
		} finally {
			setBusy(false);
		}
	}
	const current = result?.current,
		previous = result?.baseline;
	const count = (r: Audit, k: Category) => r.counts[k] || 0;
	function delta(k: Category) {
		if (!current || !previous) return "";
		const n = count(current, k) - count(previous, k);
		return " (" + (n > 0 ? "+" : "") + n + ")";
	}
	const message = t(
		"仅检查已提交的 Python、JS/TS 和部分配置文件。候选数量不代表实测性能。",
		"Checks committed Python, JS/TS and selected configuration files. Counts are not performance measurements.",
	);
	const coverage = (r: Audit) =>
		r.revision.slice(0, 10) +
		" · " +
		r.scanned +
		t(" 个文件", " files") +
		" · " +
		t("超限或解析跳过 ", "Limit or parse skips ") +
		r.skipped +
		(r.tree_truncated ? t(" · 目录截断", " · Tree truncated") : "");
	const note = t(
		"每类最多展示 20 处。0 表示规则未命中。运行时指标、SQL 执行计划及实际包体积待测。",
		"Up to 20 sites per category. Zero means no rule matched. Runtime metrics, SQL plans and bundle bytes remain unmeasured.",
	);
	function report(baseline: boolean) {
		if (!current) return;
		const r = baseline ? previous || current : current;
		const lines = [
			"# " +
				(baseline
					? t("性能基线", "Performance baseline")
					: t("性能审计", "Performance audit")),
			"",
			JSON.stringify(repo).replace(/[<>\[\]`]/g, "_") + " · " + r.revision,
			coverage(r),
			r.stack.join(", "),
			message,
			note,
			t(
				"P1–P3 表示复核顺序。先复现并记录基准，确认后再修改，按相同条件复测。",
				"P1–P3 indicate review order. Reproduce and measure before changes, then retest under the same conditions.",
			),
			"",
		];
		if (!baseline && previous)
			lines.push(
				t("对比基线 ", "Compared with ") + previous.revision,
				coverage(previous),
			);
		for (const [k, label] of categoryEntries) {
			lines.push(
				"## " + t(...label) + " · " + count(r, k) + (baseline ? "" : delta(k)),
			);
			if (!baseline)
				for (const f of r.findings.filter((item) => item.category === k)) {
					lines.push(
						"- " +
							f.priority +
							" " +
							JSON.stringify(f.path).replace(/[<>\[\]`]/g, "_") +
							":" +
							f.line +
							" — " +
							localized(rules[f.rule]),
					);
				}
		}
		download(
			baseline ? "PERFORMANCE_BASELINE.md" : "PERFORMANCE_AUDIT.md",
			lines.join("\n\n"),
		);
	}
	const button = (
		title: ReactTypes.ReactNode,
		click: () => void,
		opts: ReactTypes.ButtonHTMLAttributes<HTMLButtonElement> &
			ReactTypes.Attributes = {},
	) =>
		h(
			"button",
			{ type: "button", onClick: click, disabled: busy, ...opts },
			title,
		);
	const select = (
		title: string,
		value: string,
		change: (value: string) => void,
		items: Option[],
	) =>
		h(
			"label",
			null,
			title,
			h(
				"select",
				{
					value,
					disabled: busy || !items.length,
					onChange: (e: ReactTypes.ChangeEvent<HTMLSelectElement>) => {
						change(e.target.value);
						setResult(null);
						setError("");
					},
				},
				items.map(([id, label]) => h("option", { key: id, value: id }, label)),
			),
		);
	const versions = commits.map<Option>((c) => [
		c.hash,
		c.short + " · " + c.subject.slice(0, 45),
	]);
	const rows =
		current?.findings.filter((f) => !category || f.category === category) || [];
	return h(
		"section",
		{ className: "pa-root", "aria-busy": busy },
		h("style", null, css),
		h("h2", null, t("仓库性能分析", "Repository performance")),
		h("p", { className: "pa-muted" }, message),
		h(
			"div",
			{ className: "pa-box" },
			h(
				"div",
				{ className: "pa-row" },
				select(
					t("仓库", "Repository"),
					repo,
					(v) => {
						setRepo(v);
						setRev("HEAD");
						setBase("");
					},
					repos.map((r) => [r.id, r.id]),
				),
				select(t("分析版本", "Revision"), rev, setRev, [
					["HEAD", t("最新提交", "Latest commit")],
					...versions,
				]),
				select(t("对比基线", "Compare with"), base, setBase, [
					["", t("不对比", "No comparison")],
					...versions,
				]),
			),
			h(
				"div",
				{ className: "pa-row" },
				button(
					busy ? t("读取中…", "Reading…") : t("开始分析", "Run audit"),
					run,
					{ className: "pa-primary", disabled: busy || !repo },
				),
				button(t("刷新", "Refresh"), () => setRefresh((n) => n + 1)),
				h(
					"span",
					{ className: "pa-muted" },
					t(
						"只读 · 不执行仓库代码",
						"Read only · No repository code execution",
					),
				),
			),
			logError &&
				h(
					"p",
					{ role: "status" },
					t(
						"未获取到提交历史，请确认仓库已有提交。",
						"History unavailable. Check that the repository has commits.",
					),
				),
			error && h("p", { role: "alert", className: "pa-error" }, error),
			error === empty &&
				h("a", { href: "/git" }, t("打开仓库页面", "Open repositories")),
		),
		current &&
			h(
				React.Fragment,
				null,
				h(
					"div",
					{ className: "pa-row" },
					h("h3", null, coverage(current)),
					button(t("导出报告", "Export report"), () => report(false)),
					button(t("导出基线", "Export baseline"), () => report(true)),
				),
				previous &&
					h(
						"p",
						{ className: "pa-muted" },
						t(
							"基线（括号内为数量变化） ",
							"Baseline (count change in parentheses) ",
						) + coverage(previous),
					),
				h(
					"div",
					{ className: "pa-row" },
					current.stack.map((s) =>
						h("span", { key: s, className: "pa-tag" }, s),
					),
				),
				h(
					"div",
					{ className: "pa-grid" },
					categoryEntries.map(([k, label]) =>
						button(
							[
								t(...label),
								h("strong", { key: k }, count(current, k) + delta(k)),
							],
							() => setCategory(category === k ? "" : k),
							{ key: k, "aria-pressed": category === k },
						),
					),
				),
				h("p", { className: "pa-muted" }, note),
				h(
					"div",
					{ className: "pa-row" },
					h(
						"h3",
						null,
						(category
							? localized(categories[category])
							: t("全部线索", "All candidates")) +
							" · " +
							rows.length +
							" / " +
							(category ? count(current, category) : total(current)),
					),
					category && button(t("查看全部", "Show all"), () => setCategory("")),
				),
				rows.map((f, i) =>
					h(
						"article",
						{ className: "pa-item", key: i },
						h(
							"span",
							{ className: "pa-tag" },
							f.priority + " · " + localized(categories[f.category]),
						),
						h("code", null, f.path + ":" + f.line),
						h("p", null, localized(rules[f.rule])),
					),
				),
			),
	);
}
