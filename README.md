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

### 1.5 macOS 原生桌面应用（`Folio.app`）

基于原生 **Swift + AppKit + WKWebView + Python Sidecar** 构建，数据默认独立落盘到 `~/Library/Application Support/Folio/data`，与只读 `.app` 包物理隔离：

```sh
# 开发模式（秒级构建 dist/Folio.app，复用本机 .venv 与可选模型）
./desktop/macos/build_app.sh --mode dev

# 独立分发模式（内置便携 Python 3.12 核心运行时，并打包压缩 DMG）
./desktop/macos/build_app.sh --mode standalone --dmg

# 打开桌面应用
open dist/Folio.app
```

### 2. 可选：本机离线 AI 与双引擎 OCR

- **本机小模型（MLX）**：
  ```sh
  python3 -m venv .venv-ai
  .venv-ai/bin/pip install -r requirements-ai.txt
  ```
  权重目录名为 `qwen3-8b-4bit`（须包含 `*.safetensors`；缺失时回退 `qwen`）。查找顺序：`LOCAL_AI_MODEL`（直接指定模型目录）→ `FOLIO_MODELS_DIR` → `<FOLIO_USER_DATA>/models`（桌面端）→ 项目内 `.models/`。子进程强制离线模式运行。
- **离线 PaddleOCR（`PP-OCRv6`）**：
  ```sh
  python3.11 -m venv .venv-ocr
  .venv-ocr/bin/pip install -r requirements-ocr.txt
  ```
  离线检测与识别权重须预先放置于 `~/.paddlex/official_models/PP-OCRv6_medium_det` 与 `~/.paddlex/official_models/PP-OCRv6_medium_rec`（运行时由 `sandbox-exec` 禁网隔离调用）。
- **验证与降级说明**：若上述可选环境或权重缺失、或调用超时失败，系统会自动回退至确定性规则与 Apple Vision 首轮识别结果；可在界面右侧底部处理方式提示及「识别全文」双引擎差异栏核查实际生效状态，切勿将未就绪环境下的单引擎结果误作双引擎复核。

### 3. 运行回归测试

日常本机快速自检可运行前两项；**修改代码或提交前必须按 [AGENTS.md](./AGENTS.md) 跑通全部三项（含 Playwright 合成 UI 核验）**：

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

---

## 目录结构

| 文件 / 目录 | 说明 |
|---|---|
| `app.py` | 精简本地服务入口（暴露 `app`、`PORT`、`ROOT` 及 `load/save/view` 便捷句柄） |
| `folio/core/` | 基础设施底座：`config.py`（项目根路径、品牌色令牌、防越权词表、原子 JSON 与 A4 Word 确定性封装）、`jobs.py`（后台任务队列）、`store.py`（分案卷锁、读写、乐观锁与视图投影） |
| `folio/web/` | Flask 应用工厂与 6 个分域 Blueprint：`routes_cases.py`、`routes_reading.py`、`routes_facts.py`、`routes_trust.py`、`routes_deliverables.py`、`routes_classic.py` 与 `helpers.py` |
| `folio/ingest/` | 原件导入与识别：`scanner.py`（PDF/DOCX/图片渲染与 Apple Vision）、`photo.py` + `ocr_review.py`（禁网 PaddleOCR 融合）、`layout.py`（版面解析） |
| `folio/ai/` | 模型调度层：`runner.py` + `local_ai.py`（本机 MLX 流式调度与超时回退）、`llm_bridge.py`（显式外发授权与审计桥接） |
| `folio/reading/` | 单材料与全卷整理：`evidence.py`、`reading.py`、`chat_summary.py`、`cross_audit.py`、`reorganize.py`、`organizer.py` |
| `folio/facts/` | 模式 A 全案事实层：`case_facts.py`（行号硬校验）、`decisions.py`（持久化律师裁决）、`exporter.py`（三格式交付导出与侧车过期追踪） |
| `folio/trust/` | WP1–WP3 信任底盘：`snapshot.py`（三受众硬隔离只读快照）、`coverage.py`（五层覆盖账本与异常队列）、`ledger.py`（多凭证防重与跨合同分配台账） |
| `folio/deliverables/` | WP4 交付底座：`deliverables.py`（智能分组《证据目录》、委托人补证清单、内部核验底稿）、`drafts.py`（6 列争点核验表与单案由 Word 初稿） |
| `folio/classic/` | 向后兼容的旧版 `/classic` 买卖合同演示链路：`pack.py`、`skeleton.py`、`writer.py` |
| `folio/cli/` | 命令行与基准工具：`facts_cli.py`、`p1_benchmark.py`、`bench_models.py`、`make_samples.py` |
| `static/` | 零构建原生前端：`index.html`、`reader.js` 入口 + `static/js/`（14 个原生 ES 模块，共 15 个 JS 文件）、`reader.css` 入口 + `static/css/`（7 个分层样式表） |
| `vision.swift` / `启动办案助手.command` | Apple Vision 原生 OCR 工具源码与双击一键启动脚本 |
| `desktop/macos/` | 原生 macOS 桌面应用（Swift AppKit + WKWebView 壳、`make_icon.py` 高分图标生成与 `build_app.sh` `.app`/`.dmg` 一键打包脚本） |
| `tests/` | 23 组 Python 回归测试套件（`tests/test_*.py`）+ Playwright 合成 UI 核验脚本（`tests/reader_ui_fixture.py`、`tests/test_reader_ui.cjs`） |
| `samples/` / `示例文书/` / `packs/` | 纯合成模拟案卷样例与案由包配置 |
| `AGENTS.md` / `DESIGN.md` / `BOUNDARIES.md` / `ROADMAP.md` / `使用说明.md` | 工程协作约束、视觉交互与架构规范、产品边界、阶段路线图与律师操作手册 |

---

## 隐私与仓库规范

- `data/`、`.models/`、`.venv*` 与本机导出/基准文件均已在 `.gitignore` 中严格忽略；
- **严禁向本仓库提交任何真实案件材料、客户个人信息、真实案卷 ID 或含真实内容的测试夹具**；所有入库测试均须使用合成或彻底脱敏样例。
