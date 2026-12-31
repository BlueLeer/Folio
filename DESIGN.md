# DESIGN.md — 理卷 · Folio 前端 UI 规范与系统架构设计

> 本文档为「理卷 · Folio」的**强制性前端 UI 设计约束与系统架构规范**（由主助手与 GPT 联合评审定稿），以 Quicksilver 的 **Alabaster（雪花石膏）+ Obsidian（黑曜石）+ Geometric Precision + Acid Lime（酸橙信号）** 极简工作室语言为基准，结合中国大陆诉讼律师高强度阅卷的护眼、可读性与法律语义辨识要求制定。  
> 所有设计令牌与 [static/css/tokens.css](./static/css/tokens.css)（经 [static/reader.css](./static/reader.css) 汇总）、[static/js/](./static/js/)（经 [static/reader.js](./static/reader.js) 启动）、[static/logo.svg](./static/logo.svg) 及 [folio/core/config.py](./folio/core/config.py) 保持单一事实来源同步。

---

## 一、设计原则与视觉气质（Quicksilver 工业极简 × 诉讼证据精度）

1. **雪花石膏浅面 × 黑曜石控制台**：主阅卷工作区始终以纯白 `#FFFFFF` 与工作室雪花石膏 `#EFEFF2` / `#E8E9EE` 为底，保障长时间核对白底扫描件的眼部舒适度；黑曜石深黑 `#08080A` / `#040406` 与磨砂深层 `rgba(8,8,10,.92)` 专门用于主操作按钮、悬浮工具条、后台任务舱、原图序号锚标与关键遥测条，建立利落的高反差视觉层次。
2. **四层色彩职责严格分离（禁止单色混用）**：将色彩严格拆分为 **① 品牌与表面层、② 交互聚焦层、③ 法律语义层、④ 原图标注层** 四套独立令牌，严禁让单一 `--accent` 同时承担按钮、状态、语义与原图框职责。
3. **酸橙信号色（`#B8F200`）克制原则**：`#B8F200` 是全站唯一的超高饱和度信号色，**仅用于交互聚焦与运行中遥测**，绝不代表“已证实”或任何法律效力结论；在浅色底面上**禁止**将 `#B8F200` 用作文字、独立边框或独立焦点轮廓（对比度仅 1.1–1.3:1），仅允许作为 `#0A0B0D` 墨字的填充底色（14.76:1）或与 `#08080A` 黑曜石控件组合出现的微信号点/外光环。
4. **原件零污染 · 证据为王**：严禁对扫描原图 `<img>` 施加任何 CSS `filter`、透明度、混合模式或装饰性遮罩；叠层透明度分三档：**系统自动叠层**（事实框 `.fact-box`、定位高亮 `.point`）填充须 `≤ 8%`；**律师框选中的临时选区**（`.region`）允许 `≤ 12%`，以便看清框选范围；**律师手动标注**（`.mark` 高亮）允许 `≤ 34%`（悬停 `≤ 45%`）的荧光笔式填充，因为这是律师自己加的标记、需要醒目，并且可随时删除。三档都不得使用滤镜或混合模式，必须确保扫描原件文字与印章清晰可读。
5. **诚实状态表达与克制动效**：隐私标签默认显示静态「默认本机处理」（不以持续脉冲绿灯误导为实时网络监控）；脉冲动效仅用于真实运行中的后台任务（`#job-dock`），全站支持 `@media (prefers-reduced-motion: reduce)`。

---

## 二、设计令牌规范（Design Tokens）

### 2.1 品牌与表面层（Surface & Ink）

| CSS 变量 | 色值 | 职责 |
|---|---|---|
| `--bg-white` | `#FFFFFF` | 纯白卡片、顶栏、左右面板底色 |
| `--bg-alabaster` / `--light` | `#EFEFF2` | 页面主底色、轻胶囊底、表格表头底（与 `folio/core/config.py` 中 `BRAND_COLORS["tint"]` 同步） |
| `--bg-alabaster-deep` / `--paper` | `#E8E9EE` | 原件审阅画布舞台底色、次级分割底 |
| `--pill-light` | `#E4E5E9` | 轻量中性胶囊、默认次级按钮悬停底 |
| `--bg-obsidian` / `--accent` | `#08080A` | 主按钮底色、黑曜石控制台、选中主锚点、聚焦外框 |
| `--bg-obsidian-hover` / `--accent-hover` | `#1D1E24` | 主按钮悬停底色 |
| `--bg-pitch` | `#040406` | 极深焦点框、高亮卡片暗条 |
| `--bg-obsidian-soft` | `#14151A` | 深色控制台内嵌次级卡片/代码块底色 |
| `--ink` / `--ink-primary` | `#0B0B0E` | 主正文、标题、高对比描边 |
| `--sub` / `--ink-secondary` | `#4E5058` | 次级正文、元数据、说明文字 |
| `--ink-muted` | `#60626B` | 弱化辅助信息、页码、时间戳（浅底对比度 ≥ 5.4:1） |
| `--ink-on-dark` / `--ink-on-dark-muted` | `#FFFFFF` / `#A3A5AE` | 黑曜石深底主/次文字 |
| `--line` / `--line-strong` | `#E2E4EB` / `#C4C7D2` | 1px 表面分割线 / 控件可识别边界（关键交互控件边框须清晰可辨） |

### 2.2 交互与信号层（Interactive & Signal）

| CSS 变量 | 色值 | 约束 |
|---|---|---|
| `--lime` / `--lime-hover` | `#B8F200` / `#C7FF1A` | 仅配 `--lime-ink: #0A0B0D`（14.76:1）或在 `--bg-obsidian` 深底上使用（15.0:1） |
| `--lime-ink` | `#0A0B0D` | 酸橙填充块内唯一允许的文字色 |
| `--focus-ring` | `#0B0B0E` | 浅底键盘 `:focus-visible` 主轮廓（`2px solid`），配 `offset: 2px` |

### 2.3 法律语义层（Legal Semantics · 均满足 WCAG AA ≥ 6.5:1 + 非颜色编码）

事实性质、核验状态、裁决有效性与导出有效性分别表达，允许同条记录并存多个标签：

| 语义 | CSS 变量（背景 / 文字 / 边框） | 色值 | 对比度 | 强制非颜色编码 |
|---|---|---|---:|---|
| `occ` 客观记载 | `--occ-bg` / `--occ-fg` / `--occ-border` | `#EAF0F4` / `#344657` / `#C4D3DE` | 8.46:1 | 实心方点 + 文字（不等同于“律师已核实”） |
| `agr` 合同/文件约定 | `--agr-bg` / `--agr-fg` / `--agr-border` | `#EAF1FC` / `#284F85` / `#BDD1EE` | 7.26:1 | 实线细边 + 文字 |
| `est` 试算/推定值 | `--est-bg` / `--est-fg` / `--est-border` | `#F3EDF8` / `#60447D` / `#D6C3EA` | 6.98:1 | `≈` 前缀 + 虚线边框（`dashed`） |
| `stmt_only` 单方陈述 | `--warn-bg` / `--warn-fg` / `--warn-border` | `#FCF3DE` / `#794D0C` / `#E6C987` | 6.60:1 | 引号语义 / 警示标识 + 文字 |
| 已核实 / 有效导出 | `--ok-bg` / `--ok-fg` / `--ok-border` | `#E8F5EC` / `#1B4D2E` / `#B5DEC2` | 8.61:1 | 勾选图标 + 文字 |
| 冲突 / 高危 | `--danger-bg` / `--danger-fg` / `--danger-border` | `#FCEBED` / `#962B36` / `#E6B8BE` | 6.77:1 | 警示标识 + 文字 |
| 过期 / 需复核 | `--stale-bg` / `--stale-fg` / `--stale-border` | `#FFF0E2` / `#86450B` / `#EBC39B` | 6.56:1 | 状态文案 + 明确边框 |

### 2.4 排版、圆角、阴影与动效令牌

- **字体栈（严格零外链，优先本机已装字体并平滑回退系统字体）**：
  - 无衬线 `--font-sans`：`"Inter", -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", "Microsoft YaHei", sans-serif`
  - 等宽数据 `--font-mono`：`"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, monospace`
  - **数字与编号规则**：所有材料编号（`E01`）、页码（`1 / 12`）、金额、日期、序号（`01`）、版本（`v3`）与统计数字均强制使用 `font-family: var(--font-mono); font-variant-numeric: tabular-nums;`，金额禁止拆行。
  - **中文可读性红线**：阅卷正文保持 `15px / 1.75–1.85`；关键语义标签 `≥ 12px`；**中文正文禁止使用负字距**（紧字距 `-0.03em ~ -0.04em` 仅用于大号标题与等宽大数字）。
- **圆角层级（禁止全局一刀切）**：
  - `--radius-card: 20px`：首页大面板/案卷卡片、弹窗外壳（`dialog`）
  - `--radius-macro: 14px`：控制台卡片、任务舱、分组卡片、预览框
  - `--radius-control: 10px`：高密度目录行、输入框、事实行卡片
  - `--radius-overlay: 3px`：原图事实框（`.fact-box`）与定位高亮框（`#point` / `.issue-hl`）
  - `--radius-pill: 999px`：主次操作按钮、胶囊标签、分段 Tab、页码胶囊（**严禁**将 `999px` 应用于原图框、手动标注、OCR 正文或目录列表行）
- **动效曲线**：`--ease-out: cubic-bezier(0.22, 1, 0.36, 1)`，常规交互过渡 `0.15s–0.2s`；`@media (prefers-reduced-motion: reduce)` 下关闭所有动画与过渡。
- **Word 导出规范**：A4（210×297mm），共享模板 [folio/core/config.py](./folio/core/config.py) 默认上下边距 `25.4mm`、左右边距 `22mm`，正文 `Songti SC` 10.5pt，表头底色同步雪花石膏 `#EFEFF2` + 深墨加粗字 `#0B0B0E`（打印友好）。

---

## 三、几何图标与品牌标识规范

- **品牌标识（[static/logo.svg](./static/logo.svg)）**：采用 Quicksilver 风格的黑曜石倾斜几何折卷图形（`#08080A`）配一枚精准酸橙信号角标（`#B8F200`），须同时在 `16px`（favicon）、`26px` 与 `31px` 尺寸下保持轮廓锐利清晰。
- **功能图标系统（[static/js/dom.js](./static/js/dom.js)）**：
  - 零外部图标库，全部 31 个图标统一为 `viewBox="0 0 24 24"` 几何线性 SVG：`fill="none"`、`stroke="currentColor"`、`stroke-width="1.65"`（`more` 三点特例保持视觉平衡）、`stroke-linecap="round"`、`stroke-linejoin="round"`。
  - 所有纯图标按钮（`.ib`）点击目标不小于 `28×28px`（移动端高频按钮 `≥ 36–40px`），均须具备 `aria-label` 与 `title`。

---

## 四、核心页面展示方式与交互约束

### 4.1 首页（`#cases`）与新建案卷（`#new`）
- 顶部保留极简工作室导航栏；页面采用 Quicksilver 编辑式页头（带静态酸橙点的浅雪花石膏眉标胶囊 + 紧字距标题）+ 黑曜石精简概览控制台（展示总案卷数、待核与已核计数、默认本机状态，**模拟案卷与真实案卷口径清楚标示**）+ `20px` 圆角案卷列表卡片与胶囊操作按钮。

### 4.2 三栏阅卷主工作台（`.desk`）
```text
+-------------------------------------------------------------------------+
| #top (64px): [理卷] / 全部案件 / 案卷名  [●默认本机处理]  [事实与核查][争点与对账][交付与出稿] [···管理] |
+-----------------+---------------------------------+---------------------+
| aside (17vw)    | .viewer (1fr)                   | .inspector (27vw)   |
| 210px ~ 292px   | .strip: 标题 | 胶囊翻页 | 标注 | 缩放 | 胶囊分段 Tab: 事实|全文|笔记 |
| ─────────────── | ─────────────────────────────── | ─────────────────── |
| 分类折叠目录      | .paper (#E8E9EE 工作室舞台底)    | 重点事实 (01..k)     |
| · 材料项 + 状态   |   .frame > .sheet (原图零滤镜)    | 其他事实 (k+1..N)    |
|   (保横纵滚动位)  |     img + .fact-box + .mark +   |                     |
| ─────────────── |     #point + .region            |                     |
| 黑曜石进度微型条  | .sourceBar (等宽元数据 + 提示)    | 黑曜石主确认按钮      |
+-----------------+---------------------------------+---------------------+
                                                     [右下角 #job-dock 磨砂黑曜石舱]
```
- **响应式与断点保护**：
  - 严格保护 `1440 / 1280 / 1161 / 1160 / 1024 / 960 / 900 / 760 / 710 / 390px` 全部 10 个视口零横向溢出（禁止用 `overflow-x: hidden` 掩盖溢出）；其中 `1440 / 1280 / 1161 / 1024 / 900 / 390px` 6 个核心视口已由 `tests/test_reader_ui.cjs` 自动化覆盖，`1160 / 960 / 760 / 710px` 4 个过渡断点在改动布局或响应式规则时须人工补充抽检；
  - `390px` 等窄屏隐藏 `.more-lbl` 文字时，**必须保留 `···` 图标可见**，严禁让管理菜单变成空白热区；
  - `.paper` 内边距 `18px`（与 `viewer.js` `fitPage()` 减去 `36px` 同步），争点预览 `.viewer-frame` 内边距 `8px`（与 `issues.js` `fitIssuePreview()` 减去 `16px` 同步）。
- **滚动稳定性原则**：切换材料或局部重绘左侧目录时，**同时保留 `.directory.scrollTop` 与 `.directory.scrollLeft`**（900px 横向目录依赖 `scrollLeft`）。

### 4.3 原图事实标注叠层与 z-index 分层规范

| 层级 | 元素 / 类名 | z-index | 强制视觉与交互规范 |
|---|---|---:|---|
| 底层 | `.sheet img` | `0` | `pointer-events: none`；**禁止任何滤镜、透明度或遮罩** |
| 事实标注层 | `.fact-box` | `2`（悬停/选中 `4`） | 圆角 `3px`；默认 `1.5px solid rgba(11,11,14,.55)` + 透明填充；悬停/选中 `2px solid #08080A` + `0 0 0 2px #B8F200` + `rgba(184,242,0,.07)`；`.fact-tag` 为黑底白字等宽编号，选中切酸橙底墨字；靠顶（`y < 0.035`）用 `.tag-in` 内收；**严禁**受 `.on::before` 全局锚线影响 |
| 手动标注层 | `.mark` | `5` | 高亮 / 划线 / 批注保持三种独立可辨形态，不与自动事实框混淆。**手动标注例外**：高亮为荧光笔黄 `rgba(255,214,88,.34)`（悬停 `.45` + `2px` 黑曜石轮廓）；批注为 `7%` 墨色底 + 底部 `2px` 黑曜石内线；划线为 `2px` 琥珀色下划线 `#B4690E`（直接写在 `viewer.css` 的登记例外色，仅限手动划线，不承担任何法律语义） |
| 定位高亮层 | `#point > .point` | `6` | `pointer-events: none`；`2px solid #08080A` 轮廓（`offset 1px`）+ `0 0 0 2px rgba(184,242,0,.92)` 酸橙光环 + `8%` 酸橙透明底，只标真实坐标区 |
| 框选选区层 | `.region` | `6` | `pointer-events: none`；`1.5px solid #08080A` 轮廓 + `12%` 酸橙透明底（临时选区例外：拖动框选或点选文字行时出现，选区操作条处理完毕或开始新选择时清除，不持久化） |
| 浮动操作条 | `.popup` | `9` | `position: fixed`，磨砂黑曜石 `#08080AF0` + 胶囊按钮，钳位在顶栏 `#top` 下方 |
| 轻提示 | `#toast` | `12` | 黑曜石胶囊浮条，支持撤销按钮 |
| 后台任务舱 | `#job-dock` | `20` | 右下角磨砂黑曜石舱（`rgba(8,8,10,.92)`、`blur(14px)`、`max-height: 45dvh; overflow-y: auto`），真实运行任务显示酸橙进度条与脉冲点 |

### 4.4 交付弹窗受众防误选硬规范
- 对外《证据目录》、委托人补证清单与内部核验底稿的导出/复制按钮**必须始终显示完整受众名称**，严禁省略为仅图标或模糊简称，避免内部底稿误发对方或法院。

---

## 五、端到端系统与数据架构

```mermaid
flowchart LR
  A["原件上传<br/>PDF / JPG / PNG / DOCX"] --> B["folio/ingest/scanner.py<br/>SHA-256只读留存 + 渲染"]
  B --> C["双引擎离线 OCR<br/>Apple Vision + 禁网 PaddleOCR"]
  C --> D["单材料结构化<br/>folio/reading/ + folio/ingest/layout<br/>(本地 Qwen3-8B / 确定性回退)"]
  D --> E["信任底盘 WP1-WP3<br/>folio/trust/ (coverage / ledger / snapshot)<br/>五层覆盖账本 / 防重台账 / 三受众快照"]
  D --> F["模式 A 全案事实底座<br/>folio/facts/ (case_facts / decisions)<br/>ln行号硬校验 + 持久化裁决"]
  F --> E
  E --> H["统一交付层（复用 folio/core/config.py）<br/>folio/deliverables/ + folio/facts/exporter<br/>证据目录 / 争点初稿 / 内部底稿 / 离线看板"]
  H --> I["侧车 exports.json<br/>版本 + 16位内容指纹 + 过期联动"]
```

### 并发、持久化与双档 AI
- **Web 层**：Flask 启用 `threaded=True`（`folio/web/` 6 个分域 Blueprint，仅绑定 `127.0.0.1`），写操作通过每案卷独立 `threading.RLock()`（`folio.core.store.case_lock(cid)`）+ HTTP `X-Version` 乐观锁保护，配合 `.tmp` → `replace` 原子写盘。
- **后台执行器**：`folio/core/jobs.py` 使用标准库 `ThreadPoolExecutor(max_workers=2)`，与主请求线程解耦（`/api/jobs` 返回最近 20 条内存任务记录）。
- **单案卷目录结构**（Web 开发模式默认位于 `data/<cid>/`；macOS 原生桌面应用 `Folio.app` 下通过 `FOLIO_USER_DATA` 默认落盘至 `~/Library/Application Support/Folio/data/<cid>/`）：
  ```text
  data/<cid>/
  ├── case.json          # 案卷主状态（原件索引、docs、spans、items、case_facts、decisions、changes）
  ├── exports.json       # 独立侧车导出账本（仅记录导出版本与指纹，不污染 case.json）
  └── <source_id>/
      ├── source.<ext>   # 只读原始文件（SHA-256 校验）
      └── 0.png, 1.png   # 渲染页预览图
  ```
- **底线档（全程断网本机）**：Apple Vision + 禁网 `PP-OCRv6` + 本机 MLX `Qwen3-8B-4bit`（缺失时自动回退 `.models/qwen`）；**增强档（显式授权、默认关闭）**：通过 `folio/ai/llm_bridge.py` 或 `folio/cli/facts_cli.py` 对接外部模型，必须通过 `folio/facts/case_facts.py` 的 `verify_and_ground()` 五重本地硬校验后才允许落盘。

---

## 六、前端 UI 强制检查清单（合并前必验）

1. **零散落旧色**：`static/css/` 中禁止残留旧墨绿色硬编码，所有颜色必须引用 [static/css/tokens.css](./static/css/tokens.css) 的语义令牌；唯一登记在案的例外是 4.3 节手动标注层（`.mark` 荧光黄高亮与 `#B4690E` 琥珀划线），新增例外须先写入本文档；
2. **零外链资源**：不引入外部字体 CDN 或图标库，保持 `CSP default-src 'self'`；
3. **对比度与原图清晰度**：浅底绝不出现酸橙文字/独立焦点线；扫描原图零滤镜；叠层填充按第一章第 4 条三档上限执行（系统自动叠层 `≤ 8%`、临时选区 `≤ 12%`、手动标注 `≤ 34%` / 悬停 `≤ 45%`）；
4. **全视口与自动化校验**：修改前端代码必须通过 `static/reader.js` 及 `static/js/` 下全部 14 个 ES 模块（共 15 个 JS 文件）的 `node --check`，以及 `tests/test_reader_ui.cjs`（自动化覆盖 `1440 / 1280 / 1161 / 1024 / 900 / 390px` 6 个核心视口、翻页点击、争点 4 级预览、跨页精修、导出视图守卫与证据草稿保护）；如涉及顶栏或布局断点改动，须额外人工抽检 `1160 / 960 / 760 / 710px` 4 个过渡视口。
