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
6. **默认零外发（Local-First）**：服务仅监听 `127.0.0.1`；外部大模型接口（`llm_bridge.py`）默认关闭，仅在用户显式配置并触发时调用；案卷正文一律视为不可信证据数据（防 Prompt Injection）。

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
| `core.py` | 集中公共底座：品牌常量与设计色令牌、`LOADED_GUARD_RE`、原子 JSON 读写、显式 A4 Word 创建与 ZIP 归一化 | 跨模块共享的 Word 封装、色值、防越权词表与导出文件名清洗必须统一放此处，禁止各文件重复抄写 |
| `app.py` / `jobs.py` | Flask 路由、乐观锁 `X-Version`、分案卷锁 `_case_lock`、统一 `_send_tracked_export` 导出封装、标准库后台任务队列 | 所有写操作须校验 `X-Case: local` 与 `X-Version`；耗时任务支持 `?async=1` 返回 `202`；`split/merge/ocr/meta` 须触发 `rebind_case_facts` |
| `ingest.py` / `vision.swift` / `photo.py` / `ocr_review.py` | PDF/DOCX/图片扫描渲染（导入默认 4 并发 `FOLIO_IMPORT_WORKERS`）、Apple Vision + 离线禁网 PaddleOCR 融合（默认 2 并发 `FOLIO_OCR_WORKERS`）与置信度校准 | PDFium/LibreOffice 须保锁；PaddleOCR 须保持 `sandbox-exec` 禁网隔离；并发汇合须按原序保持字节级一致；保留人工修订行 `original` |
| `evidence.py` / `layout.py` / `reading.py` / `chat_summary.py` | 单材料版面解析、段落聚合、重点排序与会话级聊天梳理 | **禁止为单个案件打硬编码正则补丁**；系统/昵称噪声只标 `meta_noise=True`，绝不删原文 |
| `ai_runner.py` / `local_ai.py` | 本机 MLX 流式调度器（默认 `Qwen3-8B-4bit`，自动回退 `qwen`） | 超时必须保留已完成的部分结果并安全降级到确定性规则 |
| `cross_audit.py` / `case_facts.py` / `decisions.py` | 跨材料线索、模式 A 通用事实底座（`case-facts/1`）与持久化律师裁决层 | **保持案由无关**；不得依赖 `F01/F02` 易变编号匹配；OCR 修订后须实时感知并标 `stale` |
| `snapshot.py` / `coverage.py` / `ledger.py` | WP1–WP3 信任底盘：三受众硬隔离只读快照、五层覆盖账本与异常队列、多凭证防重与跨合同分配台账 | 所有对外导出必须经由 `snapshot.resolve_case_snapshot(..., audience="external"|"client_checklist")`；侧车写入绝不污染 `case.json` |
| `deliverables.py` / `drafts.py` / `facts_export.py` | 统一交付层：智能分组《证据目录》、委托人补证清单、内部核验底稿、6 列争点核验表、单案由 Word 初稿与全案事实三格式导出 | 必须复用 `core.new_a4_doc` 与 `core.save_docx_bytes` 保持 A4 与字节级可复现；网页与导出共用同一数据源 |
| `llm_bridge.py` / `facts_cli.py` / `reorganize.py` / `p1_benchmark.py` | 显式外发授权与 `outbound_audit.jsonl` 审计、CLI 精读工具、非破坏性重新整理、长卷陷阱与盲测基准 | 外部调用默认关闭，审计日志严禁落盘原始正文；CLI 禁止硬编码真实案卷 ID |
| `static/reader.js` / `static/reader.css` / `static/index.html` | 三栏阅卷界面、原图双向事实标注叠层、「3 主入口 + 1 管理菜单」顶栏、争点 4 级预览、非阻塞任务浮窗 | 无打包构建步骤；修改 CSS 须优先复用 `:root` 设计令牌，禁止内联散落样式；修改 JS 后必跑 `node --check` |
| `skeleton.py` / `packs/` / `word/` / `static/app.js` / `classic.html` | 早期 `/classic` 买卖合同卖方追款演示流 | 仅做向后兼容维护（`test_flow.py` 保护），**新功能一律建在新底座上**，禁止继续往 `/classic` 堆新特性 |

---

## 4. 数据契约要点

- **写入并发控制**：所有 `POST /api/<cid>/...` 写入接口必须携带 `X-Case: local` 和当前 `X-Version`；后端在 `_case_lock(cid)` 内校验版本并原子替换 `case.json`（`.tmp` → `replace`）。
- **坐标体系**：`spans[].box` 与 `regions[]` 均为原始预览图方向、左上角为原点的归一化 `[x, y, w, h]`（`0..1`）；页面旋转仅在显示层处理。
- **侧车文件**：`data/<cid>/exports.json` 独立记录导出版本与 16 位 `facts_fp`，删除案件时随 `data/<cid>/` 一并清除。

---

## 5. 改动与验证工作流（强制执行）

1. **先写或更新回归测试**：任何核心逻辑、边界条件或 bug 修复，必须同步补充合成用例测试。
2. **全量回归 + 语法校验**：提交前必须全部通过（当前共 21 组 Python 测试 + 前端语法校验）：
   ```sh
   for f in test_*.py; do
     .venv/bin/python "$f" || exit 1
   done
   node --check static/reader.js
   ```
3. **改前后对比要求**：涉及识别、提取、排序、跨材料核查、导出或性能的改动，必须向用户提供**可量化的改前 vs 改后对比**（条数、准确率/拒收率、耗时、字节数或行为差异），不凭主观感觉验收。
4. **服务生效验证（自动重启约定）**：只要修改了任何 Python 后端代码（`*.py`），**必须由助手自动停掉旧的 `127.0.0.1:5178` `app.py` 进程并拉起新进程**，随后验证 `/api/list` 与 `/api/jobs` 均返回 HTTP 200，不得让用户手动重启；仅修改 `static/` 静态资源时刷新浏览器即时生效。

---

## 6. 反模式清单（明确禁止）

- ❌ 为单个真实案件的偶发 OCR 错字往核心提取器塞特例正则；
- ❌ 用旧版 `q` 模糊匹配兜底绕过无效的 `ln` 行号；
- ❌ 在前端切换材料时把左侧目录 `.directory` 的 `scrollTop` 强制重置回 `0`；
- ❌ 把耗时超过 2 秒的导入/AI 重整理放进同步阻塞模态框锁死整页；
- ❌ 把小样本测试的“0 错误”写成跨案由零风险承诺。
