# 理卷 · Folio

面向中国大陆诉讼律师的**本地优先、可溯源阅卷与全案事实工作台**（MVP）。

> **核心理念**：字字回图、忠实原文、本地优先、律师裁决。  
> 详细的产品定位、执业责任与隐私红线请先阅读 [BOUNDARIES.md](./BOUNDARIES.md)。

---

## 核心能力

1. **原件只读管理与双引擎离线 OCR**
   - 支持 PDF / JPG / PNG / DOCX 导入，原件按 SHA-256 校验只读保存；支持拆分、合并、旋转与彻底删除。
   - 本机 Apple Vision 首轮识别 + 离线 PaddleOCR（`PP-OCRv6`，`sandbox-exec` 禁网隔离）二次融合；支持逐行 OCR 修订，自动保留原始识别并触发下游复核提示。
2. **原图事实标注与双向定位阅卷**
   - 左侧材料目录、中间原件预览、右侧「提取事实 / 识别全文 / 笔记」三栏联动。
   - 当前页已提取事实直接叠加标注在原图对应位置，与右侧条目序号一一对应、双向点击高亮定位；支持「重点 / 全部 / 关」一键切换与拖动框选高亮/划线/批注/补充事实。
   - 支持非破坏性「重新整理」（生成带时间戳的独立副本）与「改前对比」差异视图，绝不覆盖原案。
3. **跨案由全案事实底座（模式 A）与持久化律师裁决**
   - 通用 `case-facts/1` 数据结构，严格区分已发生事实（`occ`）、合同约定（`agr`）、算术试算（`est`）与单方陈述（`stmt_only`）。
   - 行号强校验（`ln` / `ln_end`）回绑原图坐标，拦截编造金额/日期与越权定性；支持局部定点重做（`redo`）与补传材料增量精读（`covered_pages`）。
   - 持久化律师裁决层（`decisions` + 不可变变更流水 `changes`），基于原文锚点重匹配与实时 OCR 指纹检测（`active / stale / unmatched / resolved / reverted`）。
   - 4 视图「全案事实」工作台（线索与裁决 / 时间线 / 对照矩阵 / 事实经过与导出），支持确定性导出 `.docx` / `.html`（零外链单文件）/ `.md`。
4. **严格隐私优先**
   - 默认全程本机运行（本机监听 `127.0.0.1`），外部 OpenAI 兼容 / Ollama 接口桥接默认关闭，仅在显式授权时调用。

---

## 快速开始（macOS / Apple Silicon）

### 1. 基础环境与启动

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
swiftc vision.swift -O -o vision
.venv/bin/python app.py
```

启动后浏览器访问：`http://127.0.0.1:5178/`（可先点击「体验模拟案卷」试用内置合成买卖合同样本，无需真实材料）。

> 也可以直接双击 `启动办案助手.command` 一键启动；详细交互说明见 [使用说明.md](./使用说明.md)。

### 2. 可选：本机离线 AI 与双引擎 OCR

- **本机小模型（MLX，默认 `.models/qwen3-8b-4bit`，自动回退 `.models/qwen`）**：
  ```sh
  python3 -m venv .venv-ai
  .venv-ai/bin/pip install -r requirements-ai.txt
  ```
- **离线 PaddleOCR（`PP-OCRv6`）**：
  ```sh
  python3.11 -m venv .venv-ocr
  .venv-ocr/bin/pip install -r requirements-ocr.txt
  ```
- 若未配置上述可选环境，系统会自动以确定性规则与 Apple Vision 正常降级运行。

### 3. 运行回归测试

```sh
for f in test_*.py; do
  .venv/bin/python "$f" || exit 1
done
node --check static/reader.js
# 可选（若本机已安装 playwright）：
# NODE_PATH=<playwright_parent_dir> node test_reader_ui.cjs
```

---

## 目录结构

| 文件 / 目录 | 说明 |
|---|---|
| `core.py` | 集中配置与公共底座（品牌色令牌、防越权词表、原子 JSON 读写、显式 A4 Word 与 ZIP 归一化） |
| `app.py` / `jobs.py` | 本机多线程 Flask 服务、乐观锁与分案卷锁、统一导出封装、标准库后台任务队列 |
| `ingest.py` / `vision.swift` / `photo.py` / `ocr_review.py` | 原件导入、渲染、Vision + 离线禁网 PaddleOCR 融合与低置信度降噪 |
| `evidence.py` / `layout.py` / `reading.py` / `chat_summary.py` | 版面识别、段落聚合、重点排序与会话级聊天梳理 |
| `ai_runner.py` / `local_ai.py` | 本机 MLX 流式推理调度器（带超时保护与回退） |
| `cross_audit.py` / `case_facts.py` / `decisions.py` / `facts_export.py` | 跨材料核查、通用全案事实底座（`case-facts/1`）、律师裁决层与事实交付三格式导出 |
| `snapshot.py` / `coverage.py` / `ledger.py` | WP1–WP3 信任底盘：三受众硬隔离只读快照、五层覆盖账本与异常队列、多凭证防重与跨合同分配台账 |
| `deliverables.py` / `drafts.py` | WP4 交付底座：智能分组《证据目录》、委托人补证清单、内部核验底稿、6 列争点核验表与单案由 Word 初稿 |
| `llm_bridge.py` / `facts_cli.py` / `reorganize.py` / `p1_benchmark.py` | 显式外发授权与审计桥接、CLI 精读工具、非破坏性重新整理、长卷陷阱与盲测评分基准 |
| `static/` | 原生前端界面（`index.html`、`reader.js`、`reader.css` 等，无构建步骤） |
| `test_*.py` / `reader_ui_fixture.py` / `test_reader_ui.cjs` | 20 组 Python 回归测试套件 + Playwright 端到端 UI 核验脚本（纯合成隔离样例） |
| `samples/` / `示例文书/` / `packs/` / `word/` | 纯合成模拟案卷样例与旧版买卖合同演示模块 |
| `AGENTS.md` | AI 编程助手与工程协作约束、数据契约及隐私红线 |
| `DESIGN.md` | 视觉交互设计系统（Design Tokens / 叠层规范）与系统架构 |
| `BOUNDARIES.md` | 产品定位、执业责任、隐私与工程边界规范 |
| `ROADMAP.md` | 阶段路线图、验收门槛与现阶段不做清单 |

---

## 隐私与仓库规范

- `data/`、`.models/`、`.venv*` 与本机导出/基准文件均已在 `.gitignore` 中严格忽略；
- **严禁向本仓库提交任何真实案件材料、客户个人信息、真实案卷 ID 或含真实内容的测试夹具**；所有入库测试均须使用合成或彻底脱敏样例。
