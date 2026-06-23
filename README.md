# AlphaForge · Trading Codex Plus

面向**美股与期权**的 agentic 因子研究平台，由 A 股 `minute_factor_agent` 迁移而来。
不止换市场：AlphaForge 是一个带 Agent 运行时、Skills、MCP 与不可绕过治理护栏的交易研究平台，
内置爬虫与舆情情绪面，把 **Skills 与 MCP 列为一等公民**，核心是一个**完全自主的 loop engineer**
（自主研究循环：审计数据 → 提因子 → 测 IC → 草拟策略 → 回测 → 评风险 → 横截面验证 → 组合搜索 → 定稿）。

完整迁移计划见 [`docs/migration.html`](docs/migration.html)。

## 四层架构（依赖单向向下，由 import-linter 机械验证）

```
alphaforge/
├── core/        市场无关纯函数研究底座（factors / backtest / governance / state / report / numeric）
│                铁律：不依赖任何上层，不引入 LLM / 网络 / MCP / subprocess —— 可离线单测、可逐字节回放
├── market/      市场适配层（MarketSpec 协议族 + us_equity 新写 + cn_ashare 回归保留）
│                NYSE 日历 / LULD+熔断 / split·div 复权 / ADV 选池 / T+0 结算锚点
├── options/     期权并行子系统（OptionContract / OptionQuote 契约占位，P0-4 路线）
├── providers/   统一数据源层（合成 / 爬虫 / MCP 同一抽象 + PIT + 内容寻址缓存）
│                ├─ 合成美股数据源（seeded，保证可离线端到端运行）
│                ├─ crawlers/（限速器 / 调度器 / robots / 浏览器池）
│                ├─ sentiment/（路透·彭博·WSJ 新闻 + 英文金融情绪词典 + Fear & Greed 指数）
│                └─ mcp_av / mcp_wolfram（MCP host 适配器，离线降级标 DATA_GAP）
├── kernel/      平台运行时（唯一允许 LLM / MCP / 网络 / subprocess 副作用的层）
│                ├─ runtime/    自主 loop engineer（ReAct）+ toolkit + 跨 run 产物
│                ├─ search/     密封因子发现 + GRPO×NSGA-II 组合搜索 + MCTS
│                ├─ guardrails/ 治理护栏拦截器 + 三项 P0 不变量
│                ├─ skills/     SkillRegistry + SKILL.md 描述符 + 12 个一方 Skill
│                ├─ subagents/  多视角 proposer / 对抗 critic / 六视角 advisor / swarm
│                ├─ memory/     跨 run alpha 资产库（机械 / 人工标注物理隔离）
│                ├─ mcp/        MCP host（消费外部）+ server（最小特权暴露）+ exposure_policy
│                ├─ llm/        密封 claude -p 运行 + 双轨缓存（explore/replay/auto）
│                └─ io/         事件流 + 数据新鲜度健康信号
└── apps/        CLI + stdlib HTTP server + 零依赖 GUI 仪表盘
```

## 诚实治理铁律（不可绕过）

治理从「流水线步骤」上升为**调用拦截器**，并补齐三项 P0 结构性不变量：

1. **封闭段一次性消费**（sealed-once 状态机）：以 `(panel_fingerprint, sealed_window, card_set_hash)`
   为键的持久化记录，跨进程生效；重复对 holdout 求值即抛 `SealedViolation`。
2. **能力令牌**（capability-token）：在 sealed 窗求值需内核签发的令牌，缺失 / 作用域不符即拒绝。
3. **内容寻址缓存**（content-addressed + 版本固化）：同键两哈希判口径变更，标 DATA_GAP，禁止静默覆盖。

此外：holdout 物理隔离、FDR-NW 硬门控不可放宽、试验计数（DSR 分母）、无前视 / PIT、
advisor 仅附加不翻转机械判定、模型维前视注记（供应商情绪分 / IV 标「模型回算值」）。

## 快速开始

```bash
# 依赖：python>=3.11, numpy, pandas, scipy, pyarrow
pip install -e .

# 自检环境与合成数据
python3 -m alphaforge.apps.cli doctor

# 跑一轮完整 eval（离线、合成美股数据、确定性）
python3 -m alphaforge.apps.cli pipeline --start 2025-03-03 --end 2025-05-30 --max-factors 8

# 运行自主 loop engineer（单票日内研究循环）
python3 -m alphaforge.apps.cli agent-react --symbol AAPL --task "find an intraday factor" --start 2025-03-03 --end 2025-05-30

# 情绪面 / Fear & Greed
python3 -m alphaforge.apps.cli fear-greed --start 2025-03-03 --end 2025-05-30
python3 -m alphaforge.apps.cli sentiment  --start 2025-03-03 --end 2025-05-30

# 启动 app（HTTP server + GUI 仪表盘）
python3 -m alphaforge.apps.cli serve --port 8787
# 浏览器打开 http://127.0.0.1:8787
```

GUI 仪表盘（零构建、零外部依赖、纯静态）提供：研究运行启动与监控（实时事件时间线）、
单因子 IC 热力、治理门控、组合对比、Alpha/Beta 归因、评分卡、尽调报告、顾问评审、
Fear & Greed 仪表与舆情摘要、Skills 与口径快照。

## 桌面应用（macOS .dmg）

`desktop/` 是一个 Electron 外壳：双击启动后用 PyInstaller 打出的**自包含引擎二进制**
（内置 Python 运行时 + numpy/pandas/scipy/pyarrow + alphaforge 全包 + GUI + configs，无需目标机装 Python）
拉起本地 HTTP 服务，等健康检查通过后加载 GUI 仪表盘。运行产物写到 `~/AlphaForge`。

```bash
cd desktop
npm install                 # electron + electron-builder
npm run dist                # build_engine.sh（PyInstaller）→ electron-builder --mac → .dmg
# 产物：desktop/dist/AlphaForge-0.1.0-arm64.dmg
```

`npm start` 可在开发态直接运行（用源码 `python3 -m alphaforge.apps.cli serve`，免打包）。
.dmg 未做 Apple 代码签名（无 Developer ID），首次打开需右键「打开」放行。

## eval 产物（runs/&lt;run_id&gt;/）

每轮运行产出一组可复现 JSON 产物 + `events.jsonl` + `index.json`：
`manifest · data_quality · data_freshness · news_digest · fear_greed · factors · single_factor ·
governance · significance · portfolio · market_state · alpha_beta · scorecard · discovery ·
factor_combo · candidate_comparison · factor_export · dossier_report · advisor_review`。

## 测试与架构校验

```bash
python3 -m pytest tests/ -q          # 29 项（架构 / 结算 / 市场 / 因子 / 治理 / 情绪 / 流水线 / app）
lint-imports --config pyproject.toml # 三条架构铁律契约
```

## 数据说明

平台默认使用**确定性合成美股数据**（`configs/default.toml` 的 `[data] synthetic=true`），保证在无真实供应商 /
无网络 / 无 MCP 凭据的环境下可端到端运行。接真实数据时通过 `providers/` 的 MCP host 适配器
（Alpha Vantage 等）或爬虫源供数，全部经 PIT、新鲜度与 DATA_GAP 注记后才可进面板。
真实数据未到位的字段一律标 DATA_GAP，不凭空补值，不宣称真实回放。
