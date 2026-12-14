# UI tokens 与组件样式规格

组件演示、视觉回归与发布流程见 [@prism/ui 开发指南](../frontend/packages/ui/README.md)。

> 新建组件前先读这一页。它回答一个问题：**这个组件该长什么样，颜色/尺寸该从哪来。**
> 规格的唯一定义处是 `frontend/packages/ui/src/tokens.css`（三套主题的全部 CSS 变量）和 `frontend/packages/ui/src/kit.css`（尺寸与组件样式），本文只做索引与约定。

## 1. 主题机制

三套主题，全部通过 `:root` 上的自定义属性切换，组件里不允许出现字面量颜色。

| 主题 | 选择器 | 说明 |
|---|---|---|
| 亮色（默认） | `:root` | 无需属性 |
| 深色 | `:root[data-theme="dark"]` | 深墨绿底 |
| 深黑蓝 | `:root[data-theme="midnight"]` | 近黑藏青 + 亮蓝强调 |

另有 `:root[data-scheme="dark"]`，**只**用于让原生控件（滚动条、日期选择器、输入法）跟着变暗。新增深色主题时加 `data-scheme="dark"` 即可，不要写 `[data-theme="dark"] .xxx` 的覆盖块 —— 那正是旧代码里琥珀色标签只适配了两套主题的原因。

## 2. 颜色 token

命名规则：`--<语义>-<槽位>`。`surface` 是底、`line` 是描边、`ink` 是字、`*-soft` 是弱化底。

### 基础

| token | 亮色 | 深色 | 深黑蓝 | 用途 |
|---|---|---|---|---|
| `--ink` | `#17221f` | `#e1eae8` | `#dbe6f8` | 正文、标题 |
| `--muted` | `#667873` | `#a4b6b2` | `#93a6c4` | 次要文字、占位符 |
| `--surface` | `#fff` | `#1b2626` | `#0d1420` | 卡片/浮层底 |
| `--subtle` | `#f3f7f5` | `#121b1c` | `#060a12` | 页面底、hover 底 |
| `--line` | `#dce5e1` | `#354645` | `#22304a` | 常规描边、分隔线 |
| `--input-line` | `#a9bdb6` | `#597470` | `#3c5278` | 输入类控件的 hover 描边 |
| `--card-line` | `#e4e9e8` | `rgba(255,255,255,.06)` | `rgba(255,255,255,.05)` | 卡片描边（比 `--line` 弱一档） |
| `--card-shadow` | `0 1px 2px rgba(20,37,53,.05)` | `…rgba(0,0,0,.35)` | `…rgba(0,0,0,.45)` | 卡片静置阴影 |
| `--preview-surface` | `#fff` | `#fff` | `#fff` | HTML 预览 iframe 的底色（被预览页面默认假定白底） |

### 强调

| token | 亮色 | 深色 | 深黑蓝 | 用途 |
|---|---|---|---|---|
| `--accent` | `#087f5b` | `#78d3b7` | `#6fa8ff` | 主按钮底、选中态、链接 |
| `--accent-hover` | `#066747` | `#a0e5d0` | `#9dc3ff` | 主按钮 hover |
| `--accent-soft` | `#e7f5f0` | `#233e37` | `#16233a` | 选中行底、次级按钮底 |
| `--on-accent` | `#fff` | `#122a23` | `#061020` | 主色上的文字（**不要写 `#fff`**） |
| `--focus-ring` | `rgba(8,127,91,.12)` | `rgba(120,211,183,.22)` | `rgba(111,168,255,.24)` | 焦点环 `box-shadow: 0 0 0 3px` |

### 语义（成功 / 危险 / 提示 / 警告）

| 语义 | 底 | 描边 | 字 | 弱化字 |
|---|---|---|---|---|
| 成功 | `--success` | — | — | — |
| 危险 | `--error-surface` | `--error-line` | `--error-ink` | `--danger` |
| 提示 | `--notice-surface` | `--notice-line` | `--notice-ink` | — |
| 警告 | `--warn-surface` | `--warn-line` | `--warn-ink` | `--warn-ink-soft` |
| 技能标签（紫） | `--purple-surface` | `--purple-line` | `--purple-ink` | — |

### 阴影 / 层级

| token | 用在哪 |
|---|---|
| `--shadow` | 页面级大块的通用投影 |
| `--shadow-sm` | `Tooltip`、小气泡 |
| `--shadow-md` | `Dropdown` / `Select` 弹层、`Toast` |
| `--shadow-lg` | `Modal`、`Drawer` |

深色主题下阴影必须是黑色系、透明度更高；沿用亮色的深绿投影会让浮层“浮不起来”。

## 3. 尺寸规格

| 项 | 取值 | 说明 |
|---|---|---|
| 控件高度 | 30 / 40 / 46（按钮）· 30 / 40 / 48（输入） | `small` / 默认 / `large` |
| 控件内边距 | 10 / 16 / 20（按钮）· 9 / 12 / 14（输入） | 随高度档 |
| 圆角 | 2（细条）· 4（kbd / 进度条）· 5（code / 小胶囊）· 6 · 7（小控件）· 8（控件主流）· 9（kit 控件）· 10（紧凑卡片）· 12（工具条）· 14（聊天面板）· 16（卡片/抽屉）· 999（胶囊） | 新建组件优先 8 / 16；不许出现 11 / 13 / 15 / 18 这类一次性取值 |
| 字号 | 11（极紧凑元信息）· 12（辅助）· 13（正文）· 14（控件）· 15（大号） | 只许整数，禁止 11.5 / 12.5 / 13.5 这类半像素值 |
| 字重 | 400 正文 · 600 控件与标题 | |
| 行高 | 1.5 正文 · 1.6 多行输入 | |
| 间距 | 4 / 6 / 8 / 12 / 16 | 用 `gap`，不要用 `margin-top` 堆 |
| 图标 | 14（行内）· 16（按钮内）· 22（卡片头像 glyph） | |
| 过渡 | `0.15s` 或 `0.18s`，只过渡 `background / border-color / box-shadow / color / transform` | |

> 2026-12 已把全库 49 处半像素字号统一收敛到整数档：`10.5 → 11`、`11.5 → 12`、`12.5 → 13`、`13.5 → 14`（向上取整）。半像素字号在不同 DPI 下字宽不一致，是这个界面“有的地方糊、有的地方锐”的主因，新增代码不要再引入。
>
> 同批清掉了 4 个一次性圆角：`11 → 12`（`.brand b`）、`13 → 12`（`.settings-about-mark`）、`15 → 16`（`.command-dialog`）、`18 → 16`（`.login-card`）。剩下的 5 / 7 / 9 / 10 / 14 各自成体系，见第 7 节。

## 4. 状态清单

一个组件只有默认态是不完整的，以下五个状态缺一不可：

| 状态 | 做法 |
|---|---|
| hover | 底变 `--subtle`，或描边变 `--input-line` / `--accent` |
| focus-visible | `outline: none` + `box-shadow: 0 0 0 3px var(--focus-ring)` + `border-color: var(--accent)` |
| disabled | `opacity: .5` + `cursor: not-allowed`（**不要**把颜色换成另一个灰） |
| loading | `LoaderCircle` 图标 + 禁用交互（参考 `kit.tsx` 的 `Button loading`） |
| empty | 用 `kit.tsx` 的 `Empty`，不要自己拼一段灰字 |

注意：`.ui-input` 和 `.ui-textarea` 的焦点环由外层 `.ui-input-wrap:focus-within` / 自身 `:focus` 提供，它们自身写 `outline: none` 是**正确的**；脱离外层包裹的控件（如 `.ui-select-trigger`）必须自己补焦点环。

## 5. 新建组件的模板

```css
/* features/xxx/xxx.css，由 xxx.tsx 顶部 import */
.xxx-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid var(--card-line);
  border-radius: 16px;
  background: var(--surface);
  color: var(--ink);
  font-size: 13px;
  line-height: 1.5;
  box-shadow: var(--card-shadow);
}

.xxx-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 40px;            /* 与 .ui-button 默认高度对齐，横排才齐 */
  border-radius: 9px;
  transition: background 0.15s;
}
.xxx-row:hover { background: var(--subtle); }
.xxx-row:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px var(--focus-ring);
}
.xxx-row[data-disabled="true"] { color: var(--muted); cursor: not-allowed; }
.xxx-meta { color: var(--muted); font-size: 12px; }
```

优先组合现成组件（`Card / Field / Space / Descriptions / Tag / Empty / Spin / Table / Tabs`），而不是手写 `<div style={{padding: 24}}>`。

## 6. 允许写死颜色的例外

以下场景**不**转成 token，因为它们的颜色与主题无关或有对比度要求；新增同类代码时保持同样理由，并在此登记：

| 场景 | 位置 | 理由 |
|---|---|---|
| Tooltip 反色 | `kit.css` `.ui-tooltip` | 必须与当前主题反色，用固定深/浅对 |
| 窗口按钮关闭红 | `desktop.css` `.titlebar-close:hover`（`#c42b1c`） | 对齐 Windows 系统关闭键的红，跨平台一致 |
| 在线/忙碌/离线状态点 | `desktop.css` `.status-dot` 三态（`#16a34a` / `#d97706` / `#dc2626` + 同色光晕） | 语义色需恒定，不能被主题改色 |
| 登录页渐变主视觉 | `desktop.css` `.login-*`（`#052b22 → #07513f → #07785a` 等约 24 行） | 品牌固定观感，深色主题下也是同一张图 |
| 首页/登录遮罩与强投影 | `desktop.css` `.login-card`（`0 24px 60px rgba(15,55,43,.06)`）、`.command-dialog` 遮罩 | 只在深色底上出现，与 token 化的阴影口径不同 |
| git 语义调色板 | `git.css` `.git-status` / `.git-diff-*`（绿 `#1a7f4b`、红 `#b4322a`、琥珀 `#d99b1f`、蓝 `#2f6fb5` 四色及其 dark 变体） | 与 git 客户端/GitHub 配色一致；四色各自带 `[data-scheme="dark"]` 变体，已在文件内闭环 |
| 头像 canvas 绘制 | `packages/ui/src/BuiltinAvatar.tsx` `fillStyle` | 读不到 CSS 变量 |

## 7. 已知遗留

- 第 6 节登记的字面量合计约 50 处（`git.css` 20、`desktop.css` 30），是**登记在册**的固定色，不是待清债务；新增同类代码请在表格里补一行。
- 圆角仍有 11 档（见第 3 节），暂不进一步合并：`5` 用于 kbd/code 等微件、`7` 用于小控件与列表项、`9` 是 kit 控件、`10` 是紧凑卡片，各自成体系，继续合并会打乱既有层级。

## 8. 提交前自检

1. `grep -nE '#[0-9a-fA-F]{3,8}|rgba?\(' <你改的 css>` —— 命中必须能在第 6 节找到理由。
2. 高度落在 30 / 40 / 46 / 48，圆角落 2/4/5/6/7/8/9/10/12/14/16/999，字号落 11/12/13/14/15，且**没有半像素值**。
3. hover / focus-visible / disabled 三个状态都在。
4. 用 `gap` 排版；没有为了对齐而写的 `margin-top: -1px`。
5. 切一遍「深色」和「深黑蓝」主题，确认描边和文字都还看得清。
6. `npx biome check <改动文件>` 为 0 error。

## 9. 组件 API 原则

`packages/ui/src/kit` 里**不允许出现“接受但忽略”的 prop**——它的形态模仿 antd，调用方会默认属性生效，静默丢弃比不支持更糟。

- 新增 prop 必须同时落三处：类型、实现、必要的 CSS；否则不要加进类型。
- 旧代码里 `void someProp;` 的写法已在本轮清零，`grep -n 'void [a-z]*;' packages/ui/src/kit.tsx` 应为 0 命中。
- 本轮补齐的 prop：`Empty.image`（含 `PRESENTED_IMAGE_SIMPLE` 小插画）、`Table.pagination`（传对象即渲染分页条）、`Tag.bordered`（`false` 去掉描边）、`Drawer.destroyOnHidden`（`false` 时 `Portal keepMounted`）、`Tooltip.trigger`（支持 `click`）、`Slider.tooltip`（拖动气泡）。
- 本轮删除的无效 prop：`Collapse.size`、`Collapse.ghost`、`Progress.status`（调用方唯一一处 `size="small" ghost` 已在 `ChatPanel.tsx` 清理）。

## 10. 模块边界与别名

| 别名 | 指向 | 能放什么 |
|---|---|---|
| `@ui`、`@ui/*` | `packages/ui/src` | **设计系统**：`kit`（基础控件）、`controls`、`shadcn`、`BuiltinAvatar`、`DiceAvatar`。不允许 import `api` / `stores` / `preferences` / 业务 `types` |
| `@shared/*` | `src/shared/*` | **应用层共享件**：`app/AgentAvatar`、`app/UserAvatar`、`app/VisibleWatermark`、`app/ArtifactImage`、`editor/monaco` |

判定规则：**一个组件只要 import 了 `api` / `stores` / `preferences` / 业务类型，它就不是设计系统的一部分**，放 `@shared/app`。

`packages/ui/src` 已按组拆分（对外仍只有 `@ui` / `@ui/kit` 两个入口，`kit.tsx` 只剩 61 行再导出）：

```text
packages/ui/src/
  index.ts          @ui 入口：kit + BuiltinAvatar + DiceAvatar
  tokens.css        三套主题的全部 CSS 变量（128 行，随 @ui 分发）
  kit.tsx           汇总层（61 行，纯再导出；先 import tokens.css 再 import kit.css）
  internal/         cx · types(Size/Option) · Floating(浮层定位) · toast(Toast 上下文)
  form/             button · input · field · select · checkbox · switch · slider · autocomplete · upload
  data/             table · pagination(同 table) · list · display(Progress/Descriptions/Statistic) · empty(Avatar) · tag · spin
  overlay/          modal · drawer · dropdown · popconfirm · tooltip · confirm(命令式确认框)
  nav/              tabs · collapse · menu
  layout/           space · grid · card · typography
  feedback/         alert · app(UIApp / App)
```

拆分后 `kit.tsx` 从 2088 行降到 61 行，最大单文件是 `data/table.tsx` 263 行。

`frontend/packages/ui/package.json` 是**源码包**清单（`name: @prism/ui`，`private: true`，`main` 直接指向 `src/index.ts`）：不产出构建物，靠 vite/vitest/tsconfig 的 `@ui` alias 解析。这样做的收益是边界物理化（`packages/ui/src` 里不可能 import 到 app 代码），并且将来真要发布时，只差一个 `tsup`/`vite build` 和把 alias 换成包名。


内部实现放在 `packages/ui/src/internal/`：`cx`（className 拼接）、`types`（`Size` / `Option`）、`Floating`（浮层定位与关闭）、`toast`（Toast 队列上下文）。这些不对外，`kit.tsx` 通过相对路径引用它们，组件对外 API 不变。

`packages/ui/src/index.ts` 是 `@ui` 的入口，只汇总 `kit` + `BuiltinAvatar` + `DiceAvatar`；`controls` 与 `shadcn` 因与 `kit` 有同名导出（`Button`/`Dialog`/`Input`）不并入，需要时用 `@ui/controls`、`@ui/shadcn`。

迁移状态（2026-12 已完成）：

- 全库 `../packages/ui/src/*` 相对引用 **0 处**：`kit` / `shadcn` / `controls` 共 85 个文件、147 条 import 已改为 `@ui/*`。
- `packages/ui/src` 下的 5 个兼容 shim（AgentAvatar / UserAvatar / VisibleWatermark / ArtifactImage / monaco）已删除；实现分别落在 `shared/app/*` 与 `shared/editor/monaco.ts`。
- 两个依赖应用层的测试已随组件迁到 `shared/app/`：`ArtifactImage.test.tsx`、`VisibleWatermark.test.tsx`。现在 `packages/ui/src` 里不再有任何 `api` / `stores` / `preferences` 依赖。

`tsconfig.json` 的 `paths` 必须写成相对路径（`./src/...`）且**不能带 `baseUrl`** —— TypeScript 7 已移除 `baseUrl`，写成 `"src/..."` 会直接报 TS5102/TS5090。

## 11. 命令式确认框

不要再用 `window.confirm`（原生框不跟主题、不能 i18n、在桌面端与窗口风格割裂）。用 `confirmDialog`：

```ts
import {confirmDialog} from @ui/kit;

if (!(await confirmDialog({title: t(确定删除？), danger: true}))) return;
```

- 宿主：必须在 `<App>`（`UIApp`）内使用，由它挂载确认框；没有宿主时退化为 `window.confirm`，所以单测里不会挂起。
- 选项：`title`、`description`、`okText`、`cancelText`、`danger`（危险操作时确认按钮走 `--danger` 色）。
- 返回：`Promise<boolean>`，点确定 `true`、取消/关闭/点遮罩 `false`。
- 已有测试：`packages/ui/src/confirmDialog.test.tsx`（确定 / 取消 / 无宿主回退三条用例）。

## 12. 文案与语言（设计系统内建，不依赖业务 i18n）

`@ui` 里没有任何 `usePreferences` / `t()` 依赖。组件内部的可本地化文案来自 `internal/locale.tsx`：

```ts
const {language} = usePreferences();
<UiLocaleProvider locale={language === en ? enUS : zhCN}>
  <BrowserRouter>…</BrowserRouter>
</UiLocaleProvider>
```

- 默认值：`zhCN`（不包 Provider 就是中文）。
- 内置第二语言：`enUS`。
- 自定义：实现 `UiLocale` 类型传进去即可（`close / confirm / cancel / clear / loading / noData / pageSize / prevPage / nextPage / selectPlaceholder / emptyOptions / search / showPassword / hidePassword / expandOptions` 等 17 项）。
- 已覆盖的组件：`Modal`、`Popconfirm`、`Drawer`、`Pagination`、`Table` 空态、`Spin`、`Input`（清除/搜索/密码显隐）、`Select`（占位符/空态/移除）、`AutoComplete`、`controls.tsx` 的 `Dialog`。
- 应用入口 `App.tsx` 已按语言设置注入，英文界面不再出现中文按钮。
- 测试：`packages/ui/src/locale.test.tsx`（默认中文 / 切英文后确认框与分页跟随）。

## 13. Tag 色板

`<Tag color>` 只接受 `TagColor` 联合类型（导出在 `@ui/kit`），传错会在编译期报错：

| 值 | 映射到 |
|---|---|
| `success` / `processing` / `green` | `--accent` / `--accent-soft` |
| `error` / `red` | `--error-surface` / `--error-line` / `--error-ink` |
| `warning` / `orange` / `gold` | `--warn-surface` / `--warn-line` / `--warn-ink` |
| `blue` | `--notice-*` |
| `purple` | `--purple-*`（技能标签） |
| `default` / 不传 | `--line` + `--subtle` 中性色 |

`green` / `orange` / `red` / `gold` 是 **antd 风格别名**，映射到上面的语义 token，三套主题自动跟随。2026-12 之前这些色名没有对应的 CSS 类，有 16 处 `<Tag color=orange>` 之类的写法在界面里**静默渲染成灰底**——现在补上了类名，并且类型收窄到 `TagColor`，再写错就编不过。

## 14. CopyButton

写剪贴板、成功态、定时复位、失败兜底收在一个组件里，不要再在页面里重复写 `setCopied` / `setTimeout`：

```tsx
<CopyButton value={item.id} label={t("复制 ID")} size="small" onError={onError} />
```

- `value`（必填）：要写入的文本。
- `label`：显示文案；不传则只显示图标，用 `aria-label`（文案取 `UiLocale.copy` / `UiLocale.copied`）兜底无障碍。
- `onCopied` / `onError`：接 toast 或错误上报；不传则静默失败。
- `feedbackMs`：成功态时长，默认 1500ms。
- 已迁移：`MemoryMcpAccess`（2 处）、`ArtifactPanel`、`ReplyActions`、`ChannelsPanel`、`InvitationsPanel`。`GitPanel` 的提交哈希按钮内部还有 `<code>`，暂保留自绘 `<button>`。

## 15. Skeleton

加载占位，避免数据到达时整页跳动。

```tsx
<Skeleton width={120} />                          // 一行文本
<Skeleton width={40} height={40} radius={999} />  // 头像
<SkeletonText lines={3} />                        // 多行段落，末行 60% 宽

<Table columns={cols} dataSource={rows} rowKey="id" loading={busy ? "skeleton" : false} />
```

- `Table` 的 `loading` 现在是 `boolean | "skeleton"`：`true` 仍是转圈（有数据时的遮罩），`"skeleton"` 在首屏渲染 5 行占位行。
- 动画用 `--subtle` / `--line` 渐变，`prefers-reduced-motion: reduce` 时自动降级为静态色块。
- `List` 的 `loading` 同样支持 `boolean | skeleton`（4 行占位）。
- 已接入：`ArtifactPanel`、`BackupPanel`（Table）、`ApprovalPanel`（List）。
- 测试：`packages/ui/src/data/skeleton.test.tsx`（占位块渲染 / `loading="skeleton"` 出 5 行 / `loading` 仍转圈）。

## 16. Table 列排序

给列加 `sorter` 即可点击表头排序，**不传就完全保持原行为**：

```tsx
const columns: TableColumnsType<Run> = [
  {title: "耗时", dataIndex: "duration_ms", sorter: true},            // 按该列值比较
  {title: "开始", dataIndex: "started_at", sorter: (a, b) => …},      // 自定义比较
];
```

- 点击循环 **升序 → 降序 → 原始顺序**，同一时刻只有一列参与排序。
- 表头渲染 `<button class="ui-table-sort">`，激活时加 `is-active` 与 `aria-sort="ascending|descending"`。
- 排序是**纯前端**的：只对传进来的 `dataSource` 排序，不触发请求；服务端排序仍由调用方在 `onChange` 里处理（尚未实现，需要时再加 `onSortChange`）。
- 列的 `key` 默认取 `dataIndex`，两列指向同一字段时请显式给 `key`，否则 React 会报重复 key。
- 测试：`packages/ui/src/data/table.test.tsx`（只有 sorter 列出按钮 / 三态循环 / `aria-sort` 同步）。

## 17. Table 行选择

受控组件：传入当前选中 key 与回调，表头自动出现全选框（半选态由 `indeterminate` 表示）。

```tsx
const [selected, setSelected] = useState<string[]>([]);

<Table
  columns={cols}
  dataSource={rows}
  rowKey="id"
  rowSelection={{
    selectedRowKeys: selected,
    onChange: (keys, rows) => setSelected(keys),
    getCheckboxProps: (record) => ({disabled: !record.canDelete}),
  }}
/>
```

- `selectedRowKeys` / `onChange` 必填；`getCheckboxProps` 用来禁用个别行（禁用行不参与全选）。
- 行的复选框会 `stopPropagation()`，避免触发 `onRow().onClick`。
- 无障碍文案走 `UiLocale.selectAll` / `UiLocale.selectRow`（中英各一套）。
- 空态 `colSpan` 会自动加 1；不传 `rowSelection` 时 DOM 与之前完全一致。
- 测试：`packages/ui/src/data/tableSelection.test.tsx`（复选框数量 / 单行回传 / 全选与取消）。

## 18. Field 校验态

`Field` 负责 label、必填标记、错误文案，并把无障碍属性透传给里面的控件：

```tsx
<Field label="名称" required error={errors.name} extra="最多 64 字符">
  <Input value={name} onChange={…} />
</Field>
```

- `required` → label 后显示红色 `*`，控件拿到 `aria-required`。
- `error` → 容器加 `is-invalid`（输入框/文本域/选择器的描边转 `--error-line`），控件拿到 `aria-invalid` 与 `aria-describedby`（指向错误节点），错误节点 `role="alert"`。
- `extra` 是补充说明，**有 error 时不显示**，避免两行文案打架。
- 测试：`packages/ui/src/form/field.test.tsx`（星号 + `aria-required` / 错误关联 / extra 让位）。

## 19. Tooltip 的延迟与触发

```tsx
<Tooltip title="复制 ID"><button …>…</button></Tooltip>
<Tooltip title="点开" trigger="click" openDelay={0}>…</Tooltip>
```

- `trigger`：默认 `["hover", "focus"]`，可加 `"click"`。
- `openDelay`：默认 **300ms**，避免鼠标扫过时闪一片提示；传 `0` 立即打开。
- 位置由 `internal/Floating` 计算，底部空间不足会自动向上翻转，贴边会被夹在视口内。
- **不再额外包一层 DOM**：单个子元素时，事件与 `ref` 直接 `cloneElement` 挂到子元素上（`className` 会合并），所以用它替换 `title="…"` 不会改变盒模型；只有多子节点/纯文本才退回 `<span class="ui-tooltip-anchor">` 包裹。
- **纯文本 `title` 会自动变成子元素的 `aria-label`**（子元素自己已有 `aria-label` 时保留原值），读屏用户不用悬停也能知道含义。
- 已迁移：全库真实 DOM `title="…"` 从 35 处降到 **1 处**（`<summary>` 那处故意保留——`<details>` 里 summary 必须是直接子元素，包 Tooltip 会破坏折叠语义）。`<iframe>` 的 `title` 也保留：那是无障碍硬要求，不是提示。
- 两个迁移坑：① 在 `.map()` 里包 Tooltip 时，`key` 要挪到 `<Tooltip key=…>` 上；② 元素原本的 `title` 若是 `iframe`，改用 Tooltip 会触发 `a11y/useIframeTitle`。

## 20. 本地测试并发

`vitest.config.ts` 里 `maxWorkers: 2` 是**故意的**：这台开发机 22 核，默认会起 22 个 jsdom worker，把内存吃光后大量用例会在 5s 默认超时上随机失败（表现为 `act()` 超时、`Timeout terminating forks worker`）。

- 内存充足时可以临时 `--maxWorkers=6` 加速。
- 判断“是不是真回归”的方法：单跑那个测试文件；单独通过而全量失败，通常是并发/内存问题，不是代码问题。

## 21. 发布构建（dist）

应用内开发仍然走 `@ui` alias 指向 `packages/ui/src`；只有在**要发给第二个消费者**时才需要产出 dist：

```bash
cd frontend && npm run build:ui
```

产物：

```text
packages/ui/dist/
  index.js        48 KB（ESM；react / react-dom / @base-ui / lucide / @dicebear 全部 external）
  style.css       51 KB（tokens + kit + controls + shadcn + watermark 按顺序拼接）
  types/**/*.d.ts 类型声明（tsc --emitDeclarationOnly）
```

- `package.json` 的 `main`/`types`/`exports` 已指向 dist，`files: ["dist"]`，可直接 `npm pack`。
- **样式必须显式引入**：`import "@prism/ui/style.css"`。打包器不会为“仅被组件 import 的 CSS”产出文件，所以 `scripts/build-css.mjs` 显式拼接；这也意味着包不会偷偷注入 `<style>`。
- 踩过的坑：`sideEffects` 必须是 `["**/*.css"]`，写成 `["*.css"]` 只匹配根目录，嵌套 CSS 会被当成无副作用摇掉。
- `packages/ui/package.json` 曾因写入带 BOM 导致 `JSON.parse` 失败，现在已去掉 BOM。
