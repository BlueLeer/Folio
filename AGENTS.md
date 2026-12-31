# AGENTS.md — 理卷 · Folio 编程助手与工程协作约束

> 本文件供所有接入本仓库的 AI 编程助手（Antigravity、Codex、Claude Code 等）与协作者在动代码前阅读并严格遵守。产品与执业底线同时受 [BOUNDARIES.md](./BOUNDARIES.md) 约束；视觉与系统架构见 [DESIGN.md](./DESIGN.md)；阶段路线图见 [ROADMAP.md](./ROADMAP.md)。

---

## 1. 项目定位与核心不变量（不可破坏）

**理卷 · Folio** 是面向中国大陆诉讼律师的**本地优先、可溯源阅卷与全案事实工作台**（macOS / Apple Silicon，单机 Flask + 原生 ES Module 前端，零前端构建步骤）。

以下 6 条是系统最高优先级不变量，任何功能改动都不得破坏：

1. **原件只读与哈希守恒**：上传的原件保存为 `data/<cid>/<source_id>/source.*`，记录 SHA-256，拆分、合并、旋转、OCR 修订、重新整理和导出均**绝不修改或覆盖原件**。
2. **字字回图与行号硬校验**：`case-facts/1` 中的每条记载必须通过 1-based 行号（`ln` / `ln_end` / `qx_ln`）或逐字子串回查真实 OCR `spans[]`，绑定到真实 `sids` 与归一化 `regions` 坐标；无坐标依据、金额/日期无法严格命中原文、或行号越界的条目必须拒收并签发 `redo` 票据，**严禁回退猜测或脑补**。
3. **禁止升级定性**：严格区分 `occ`（已发生）、`agr`（合同/文件约定）、`est`（推算/试算）与 `stmt_only`（单方陈述）。禁止将单方聊天自述、申请/办理中、同名/同日记录或单笔转账升级为“已证实事实”“已办结”或法律定性结论。
4. **律师裁决持久与防误覆盖**：人工修订（`edited`、`pinned`、`removed_items`、`marks`、`original` OCR 原值）和律师裁决（`decisions` + 不可变流水 `changes`）在重新整理、局部 `redo`、增量补传与手工拆并后必须保留或正确标为 `stale`/`unmatched`，绝不静默丢弃或自动归档。
5. **只读导出与过期联动**：`GET /api/<cid>/facts/export/<fmt>` **绝不修改 `case.json` 字节**；导出记录写入独立侧车 `data/<cid>/exports.json`，并通过确定性内容指纹（`facts_fingerprint`）实时判断既有导出是否过期；Word `.docx` 保持同输入字节级 SHA-256 可复现。
6. **默认零外发（Local-First）**：服务仅监听 `127.0.0.1`；外部大模型接口（`folio/ai/llm_bridge.py`）默认关闭，仅在用户显式配置并触发时调用；案卷正文一律视为不可信证据数据（防 Prompt Injection）。

---

## 2. 隐私与 Git 严禁红线（最高红线）

- **严禁将任何真实案卷资料推送到 Git 仓库**：
  - `data/`、`.models/`、`.venv*`、`vision`、`packet*.json`、`facts*.json`、本地基准与 A/B 报告文件均在 `.gitignore` 中排除，任何时候不得 `git add -f`。
  - **源码、注释、CLI 帮助文案、测试夹具与文档中严禁出现**：真实当事人姓名、身份证号、真实企业/医院/项目名、真实 32 位案卷 ID、真实聊天原文，以及含本机用户名的绝对路径（如个人主目录绝对路径）。
- **严禁向外部模型发送真实案卷数据**：请外部 Agent 评审方案或代码时，只提供脱敏后的架构、代码片段和合成样例，并在隔离目录（如 `/tmp`）运行。
- **严禁修改 `data/` 下已保存的真实原案与用户手工复核副本**：所有测试与验证必须在 `TemporaryDirectory` 隔离目录或内存深拷贝中执行；重新整理与全案精读默认生成独立带时间戳副本。
- **每次提交前必须执行脱敏自检**：检查 `git status --short` 确认无 `data/` 或本地数据文件，并对 `git diff --cached` 做敏感词与 32 位案卷 ID 扫描，确认 **0 命中** 后才允许 `git commit` / `git push`。

---

## 3. 代码模块地图与修改边界

| 模块 | 职责 | 修改约束 |
|---|---|---|
| `folio/core/` (`config.py`, `jobs.py`, `store.py`) | 集中公共底座：`PROJECT_ROOT`、品牌色令牌、`LOADED_GUARD_RE`、原子 JSON 读写、显式 A4 Word 创建与 ZIP 归一化；后台任务队列；分案卷锁 `case_lock`、乐观锁与 `view()` 投影 | 跨模块共享的 Word 封装、色值、防越权词表、路径解析与导出文件名清洗必须统一放 `config.py`，禁止各文件重复抄写 |
| `folio/web/` + 根目录 `app.py` | Flask 应用工厂（`create_app`）、共享导出/导入管线（`helpers.py`）与 6 个分域 Blueprint（`routes_cases` / `routes_reading` / `routes_facts` / `routes_trust` / `routes_deliverables` / `routes_classic`） | 所有写操作须校验 `X-Case: local` 与 `X-Version`；耗时任务支持 `?async=1` 返回 `202`；`split/merge/ocr/meta` 须触发 `rebind_case_facts`；`app.py` 仅做薄入口并保持 `app.ROOT` 与 `store.ROOT` 同步 |
| `folio/ingest/` (`scanner.py`, `photo.py`, `ocr_review.py`, `layout.py`) + `vision.swift` | PDF/DOCX/图片扫描渲染（导入默认 4 并发 `FOLIO_IMPORT_WORKERS`）、Apple Vision + 离线禁网 PaddleOCR 融合（默认 2 并发 `FOLIO_OCR_WORKERS`）、版面解析与置信度校准 | PDFium/LibreOffice 须保锁；PaddleOCR 须保持 `sandbox-exec` 禁网隔离；并发汇合须按原序保持字节级一致；保留人工修订行 `original` |
| `folio/ai/` (`runner.py`, `local_ai.py`, `llm_bridge.py`) | 本机 MLX 流式调度器（默认 `Qwen3-8B-4bit`，自动回退 `qwen`）与外部大模型显式授权审计桥接 | 本机超时须保留部分结果并安全回退；外部调用默认关闭，审计日志严禁落盘原始正文 |
| `folio/reading/` (`evidence.py`, `reading.py`, `chat_summary.py`, `cross_audit.py`, `reorganize.py`, `organizer.py`) | 单材料提取、段落聚合、重点排序、会话级聊天梳理、跨材料核查、非破坏性重新整理与智能目录规划 | **禁止为单个案件打硬编码正则补丁**；系统/昵称噪声只标 `meta_noise=True`，绝不删原文 |
| `folio/facts/` (`case_facts.py`, `decisions.py`, `exporter.py`) | 模式 A 通用事实底座（`case-facts/1`）、持久化律师裁决层与三格式导出/侧车过期追踪 | **保持案由无关**；不得依赖 `F01/F02` 易变编号匹配；OCR 修订后须实时感知并标 `stale` |
| `folio/trust/` (`snapshot.py`, `coverage.py`, `ledger.py`) | WP1–WP3 信任底盘：三受众硬隔离只读快照、五层覆盖账本与异常队列、多凭证防重与跨合同分配台账 | 所有对外导出必须经由 `snapshot.resolve_case_snapshot(...)` 且 `audience` 须为 `"external"` 或 `"client_checklist"`；侧车写入绝不污染 `case.json` |
| `folio/deliverables/` (`deliverables.py`, `drafts.py`) | 统一交付层：智能分组《证据目录》、委托人补证清单、内部核验底稿、6 列争点核验表与单案由 Word 初稿 | 必须复用 `folio.core.config.new_a4_doc` 与 `folio.core.config.save_docx_bytes` 保持 A4 与字节级可复现；网页与导出共用同一数据源 |
| `folio/cli/` (`facts_cli.py`, `p1_benchmark.py`, `bench_models.py`, `make_samples.py`) | 命令行精读工具、长卷陷阱与盲测基准、模型评测与合成样例生成 | CLI 禁止硬编码真实案卷 ID；推荐使用 `.venv/bin/python -m folio.cli.<name>` 调用 |
| `folio/classic/` (`pack.py`, `skeleton.py`, `writer.py`) + `packs/` + `static/app.js` / `classic.html` | 早期 `/classic` 买卖合同卖方追款演示流 | 仅做向后兼容维护（`tests/test_flow.py` 保护），**新功能一律建在新底座上**，禁止继续往 `/classic` 堆新特性 |
| `static/` (`reader.js` + `js/*.js`、`reader.css` + `css/*.css`、`index.html`、`logo.svg`) | 零构建原生 ES 模块（`reader.js` 入口 + `static/js/` 14 模块，共 15 个 JS 文件）与 Quicksilver 分层样式（7 模块）：Alabaster 浅面 + Obsidian 控制台 + Acid Lime 信号点 + 几何线性图标 | 严格遵守 [DESIGN.md](./DESIGN.md) 前端 UI 约束：颜色必须走 `css/tokens.css` 四层语义令牌（禁止散落硬编码色值，唯一例外为 DESIGN.md 4.3 节登记的手动标注层配色）；原图叠层按 DESIGN.md 三档透明度上限执行；保持 `reader.css` 的 `@import` 层叠顺序；`#B8F200` 禁止做浅底文字/法律效力语义；原图禁止滤镜与高不透明遮罩；修改 JS/CSS 后必跑全模块 `node --check` 与 `tests/test_reader_ui.cjs` |
| `desktop/macos/` (`Sources/*.swift`, `build_app.sh`, `make_icon.py`) | 原生 macOS 桌面应用壳（Swift AppKit + WKWebView + Python Sidecar）与 `.app`/`.dmg` 打包脚本 | 须保持用户数据经 `FOLIO_USER_DATA` 与只读 `.app` 包物理隔离；改动桌面配置或打包逻辑后必跑 `tests/test_desktop_config.py` |

---

## 4. 数据契约要点

- **写入并发控制**：所有 `POST /api/<cid>/...` 写入接口必须携带 `X-Case: local` 和当前 `X-Version`；后端在 `folio.core.store.case_lock(cid)` 内校验版本并原子替换 `case.json`（`.tmp` → `replace`）。
- **坐标体系**：`spans[].box` 与 `regions[]` 均为原始预览图方向、左上角为原点的归一化 `[x, y, w, h]`（`0..1`）；页面旋转仅在显示层处理。
- **侧车文件**：`data/<cid>/exports.json` 独立记录导出版本与 16 位 `facts_fp`，删除案件时随 `data/<cid>/` 一并清除。

---

## 5. 改动与验证工作流（强制执行）

1. **先写或更新回归测试**：任何核心逻辑、边界条件或 bug 修复，必须同步补充合成用例测试。
2. **全量回归 + 语法校验 + 前端 UI 验收**：日常快速自检可先跑前两项；**提交前必须全部通过**（23 组 Python 测试 + 全部 15 个前端 JS 文件语法校验 + Playwright 合成 UI 测试）：
   ```sh
   for f in tests/test_*.py; do
     .venv/bin/python "$f" || exit 1
   done
   for f in static/reader.js static/js/*.js; do
     node --check "$f" || exit 1
   done
   # 将路径替换为本机安装 playwright 的 node_modules 目录：
   NODE_PATH="/path/to/playwright/node_modules" node tests/test_reader_ui.cjs
   ```
3. **改前后对比要求**：涉及识别、提取、排序、跨材料核查、导出或性能的改动，必须向用户提供**可量化的改前 vs 改后对比**（条数、准确率/拒收率、耗时、字节数或行为差异），不凭主观感觉验收。
4. **桌面端与服务生效验证（自动同步/重启约定）**：用户日常使用 macOS 桌面端 `dist/Folio.app`（其内置资源目录为 `dist/Folio.app/Contents/Resources/`，响应头已设 `Cache-Control: no-store`）：
   - **仅修改前端静态资源（`static/`）**：改动完成后**必须立即**执行 `rsync -a --exclude '.DS_Store' static/ dist/Folio.app/Contents/Resources/static/` 同步进桌面端包内（若 `dist/Folio.app` 存在），让用户直接在桌面端按 `⌘+R` 刷新即可看到最新结果，无需重启应用；
   - **修改 Python 后端代码（`folio/`、`app.py`、`packs/`）**：改动完成后**必须**将对应文件同步至 `dist/Folio.app/Contents/Resources/`，并自动重启正在运行的 `Folio.app`（如本地同时跑着独立 `127.0.0.1:5178` `app.py` 进程也一并重启并验证 `/api/list` 与 `/api/jobs` 返回 HTTP 200）；
   - **修改桌面壳源码（`desktop/macos/Sources/`）**：须执行 `desktop/macos/build_app.sh` 重新打包并重启 `Folio.app`。

---

## 6. 反模式清单（明确禁止）

- ❌ 为单个真实案件的偶发 OCR 错字往核心提取器塞特例正则；
- ❌ 用旧版 `q` 模糊匹配兜底绕过无效的 `ln` 行号；
- ❌ 在前端切换材料时把左侧目录 `.directory` 的 `scrollTop` 或 `scrollLeft` 强制重置回 `0`；
- ❌ 把耗时超过 2 秒的导入/AI 重整理放进同步阻塞模态框锁死整页；
- ❌ 把小样本测试的“0 错误”写成跨案由零风险承诺；
- ❌ 在前端引入外链字体/CDN、对扫描原图加滤镜/高不透明遮罩、把 `#B8F200` 用作浅底文字或法律已证实状态、或把 `999px` 胶囊圆角套用到原图框/OCR 正文/目录行；
- ❌ 用全局 `overflow-x: hidden` 掩盖窄屏布局溢出，或把交付按钮受众名称缩写成易误选的纯图标。
