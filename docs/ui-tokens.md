# UI tokens 与组件样式规格

> 新建组件前先读这一页。它回答一个问题：**这个组件该长什么样，颜色/尺寸该从哪来。**
> 规格的唯一定义处是 `frontend/src/styles/style.css`（颜色）和 `frontend/src/shared/ui/kit.css`（尺寸），本文只做索引与约定。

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
| 圆角 | 6（小色块）· 8（控件主流）· 9（kit 控件）· 10（紧凑卡片）· 12（工具条）· 16（卡片/抽屉）· 999（胶囊） | 首选 8 / 16；小数圆角一律不许 |
| 字号 | 11（极紧凑元信息）· 12（辅助）· 13（正文）· 14（控件）· 15（大号） | 只许整数，禁止 11.5 / 12.5 / 13.5 这类半像素值 |
| 字重 | 400 正文 · 600 控件与标题 | |
| 行高 | 1.5 正文 · 1.6 多行输入 | |
| 间距 | 4 / 6 / 8 / 12 / 16 | 用 `gap`，不要用 `margin-top` 堆 |
| 图标 | 14（行内）· 16（按钮内）· 22（卡片头像 glyph） | |
| 过渡 | `0.15s` 或 `0.18s`，只过渡 `background / border-color / box-shadow / color / transform` | |

> 2026-12 已把全库 49 处半像素字号统一收敛到整数档：`10.5 → 11`、`11.5 → 12`、`12.5 → 13`、`13.5 → 14`（向上取整）。半像素字号在不同 DPI 下字宽不一致，是这个界面“有的地方糊、有的地方锐”的主因，新增代码不要再引入。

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
| 登录页渐变主视觉 | `desktop.css` `.desktop-auth-*` | 品牌固定观感，不随主题变 |
| 在线/忙碌/离线状态点 | `desktop.css` `.status-*` | 语义色需恒定（绿/橙/红） |
| git diff 增删改色 | `git.css` | 与 git 客户端约定俗成一致 |
| 头像 canvas 绘制 | `shared/ui/BuiltinAvatar.tsx` | `fillStyle` 读不到 CSS 变量 |

## 7. 已知遗留

- `.ui-tag-purple` 仍是浅色 + `[data-scheme="dark"]` 成对硬编码（`kit.css`），深黑蓝下沿用深色主题的紫，未做第三套。
- `git.css` 中约 18 处语义色、`desktop.css` 中约 30 处品牌/状态色仍为字面量。

## 8. 提交前自检

1. `grep -nE '#[0-9a-fA-F]{3,8}|rgba?\(' <你改的 css>` —— 命中必须能在第 6 节找到理由。
2. 高度落在 30 / 40 / 46 / 48，圆角落 6/8/9/10/12/16，字号落 11/12/13/14/15，且**没有半像素值**。
3. hover / focus-visible / disabled 三个状态都在。
4. 用 `gap` 排版；没有为了对齐而写的 `margin-top: -1px`。
5. 切一遍「深色」和「深黑蓝」主题，确认描边和文字都还看得清。
6. `npx biome check <改动文件>` 为 0 error。
