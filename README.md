# 业绩数据分析AI助手

基于 Flask 的业绩数据分析AI助手，提供命令行取数调试台与 Web 页面两种使用方式。用户用自然语言查询 SQLite 中的员工过程数据与业绩数据，系统判断需求类型并调度取数、分析、图表、报告四类能力。

取数采用「模型出意图、代码拼 SQL」：模型只输出结构化查询 spec（指标、维度、过滤条件），聚合口径由 `nl2sql.py` 的指标注册表统一拼装成参数化 SQL，模型不直接写 SQL，避免结果像样但算错。Web 版在取数之上提供分析目标确认、SSE 进度推送、暂停恢复、会话与报告持久化，并复用同一套核心层；项目附带 LangSmith 的 NL2SQL 评估、任务级 Agent 评估与周报/月报 PPTX/PDF 生成流水线。

## 功能

- **取数**：模型输出结构化 spec，注册表生成参数化 SQL。命令行调试台展示 spec、SQL、结果与摘要；Web 版纯取数只展示数据结果与摘要，不展示 SQL。
- **需求分流**：先判断问题属于取数 / 分析 / 图表 / 报告 / 其他；单一意图走固定计划，多意图或「其他」交给模型规划执行顺序。
- **分析**：按「定目标 → 看数据 → 找异常和差异 → 提假设 → 拆指标 → 选模型验证 → 解释结论 → 写建议报告」八步执行，三次模型调用完成三组步骤；报告给出核心结论与「置信度：NN 分」，并落盘为 Markdown。
- **图表**：把取数结果转成 echarts 配置，Web 版在页面内直接渲染；用户要求「分别 / 分开 / 多张」时按指标拆图。
- **周报/月报**：解析问题中的日期，调用 `weekly_month_report` 流水线取数、算指标、排版并生成 PPTX 与 PDF，页面直接下载。
- **连续追问**：保留最近几轮对话，含「这、那、刚才、再」等指代词时把上一轮问题一并交给 NL2SQL。
- **Web 交互**：会话列表与问答记录持久化，分析目标在页面上确认，执行进度通过 SSE 实时推送，关闭页面在步骤边界暂停、重进后继续，报告支持流式输出与下载。
- **展示口径**：字段名含「金额」且不含「率」的数值列换算为万元并保留两位小数；比率列转百分数保留两位小数；电话码四舍五入取整。金额换算只用于展示，不改动数据库中的原始值。
- **安全边界**：生成 SQL 只允许单条 SELECT、白名单表与 LEFT JOIN，过滤值和 limit 全部参数绑定。

## 项目结构

```
Business-Analysis-Agent/
├─ config.py                     公共配置：路径、模型接口、Web 服务参数
├─ nl2sql.py                     NL2SQL：spec 提示词、注册表、SQL 拼装、执行与取数摘要
├─ assistant_core.py             核心层：需求分流、三组分析、图表配置、报告步骤、状态机
├─ performance_assistant_web.py  Web 入口：Flask 路由、登录、后台任务
├─ app_db.py                     应用库：用户、会话、消息、任务、任务事件与用户偏好
├─ manage_users.py               按 users.csv 批量新增账号或重置密码
├─ templates/index.html          Web 页面
├─ Dockerfile                    容器镜像：依赖、中文字体与 Chromium，监听 0.0.0.0
├─ docker-compose.yml            容器编排：端口映射、环境变量、应用库与报告挂载
├─ .dockerignore                 构建上下文排除项
├─ .env.example                  环境变量模板（复制为 .env 后填写）
├─ eval/                         评估：黄金集、评估器、LangSmith 同步、任务级 Agent 评估
├─ tests/                        测试：unit / integration / golden(L3) / smoke(L4)
├─ weekly_month_report/          周报/月报流水线：取数快照、指标计算、版面 JSON、PPTX/PDF
├─ docs/                         原始 Excel 数据（本地保留，不跟踪）
├─ data.sqlite                   业务数据库（过程数据 + 业绩数据，只读查询，随仓库提供）
├─ app.sqlite                    应用库（用户、会话、任务事件，运行时生成）
├─ reports/                      分析报告 Markdown 与下载的报告（按用户分子目录，运行时生成）
├─ .github/workflows/tests.yml   CI：跑测试并检查整体与分模块覆盖率
├─ pytest.ini / .coveragerc      测试标记与覆盖率统计范围
├─ agent_clone.py                基于 docs Excel 明细的独立问答脚本（仅本地保留）
└─ plan.md                       设计草稿（仅本地保留）
```

业务库 `data.sqlite` 随仓库提供；应用库 `app.sqlite`、分析报告、评估产物与周报/月报生成物只在本地保留，不进入版本库；`agent_clone.py`、`plan.md`、`users.csv` 与 `docs/` 同样在 `.gitignore` 中排除。

## 环境准备

- Python 3.12，依赖见 `requirements.txt`：

```powershell
pip install -r requirements.txt
```

- 生成周报/月报依赖 Playwright 的 Chromium，首次使用需安装浏览器：

```powershell
python -m playwright install chromium
```

- 复制环境变量模板并填写，至少要填 `AGICTO_API_KEY`（Agicto 模型接口 Key）与 `SECRET_KEY`（Web 会话签名）；要跑 LangSmith 评估再补 `LANGSMITH_API_KEY`：

```powershell
Copy-Item .env.example .env
```

- 本地启动时 [config.py](config.py) 会自动读取项目根目录的 `.env`，已存在的环境变量优先，所以也可以不用 `.env`，直接在当前 shell 用 `$env:AGICTO_API_KEY="你的 Key"` 设置。`.env` 不进入版本库，容器部署由 compose 注入同一份 `.env`。

- Web 版页面通过 jsdelivr CDN 加载 echarts，运行时需要能访问网络。

## 公共配置

路径、模型接口与 Web 服务参数统一写在 [config.py](config.py)，入口与核心层都从这里读取，避免同一项配置分散在多处：

- 路径：`BASE_DIR`、`DATA_DB_PATH`、`APP_DB_PATH`、`REPORT_DIR`，其中 `APP_DB_PATH`、`REPORT_DIR` 可用同名环境变量覆盖，容器里指向挂载目录
- 模型接口：`LLM_BASE_URL`、`DEFAULT_MODEL`、`THINKING_DISABLED`
- Web 服务：`WEB_HOST`、`WEB_PORT`，可用同名环境变量覆盖，容器里改为 `0.0.0.0`

各入口自身专用的参数保留在对应文件，例如 Web 版的 `SESSION_TITLE_LIMIT`、`WEB_THREADS`（waitress 线程数，默认 16，容器里调到 64）与 `WEB_AUTO_OPEN`（启动后是否自动打开浏览器，默认开启，容器里关闭）。

## 使用方式

### 1. 命令行取数调试台

```powershell
python nl2sql.py "各员工回收金额排名前 5"
```

带参数时直接执行该问题，之后进入循环问答；空行或 `exit` / `quit` 退出。每轮输出 spec、SQL、结果表格与摘要，适合调试提示词与核对口径。

### 2. Web 版

确保根目录已有 `.env` 并填好 `SECRET_KEY` 与 `AGICTO_API_KEY`（见「环境准备」）。首次使用先预置账号（密码交互输入）：

```powershell
python performance_assistant_web.py --create-user alice
```

批量维护账号时编辑 `users.csv`（每行 `用户名,密码`，`#` 开头为注释）后执行：

```powershell
python manage_users.py
```

然后启动服务：

```powershell
python performance_assistant_web.py
```

启动时自动读取 `.env`，无需再在终端设置 Key。服务默认监听 `http://127.0.0.1:5000`，启动后自动打开浏览器（`WEB_AUTO_OPEN=0` 可关闭，`WEB_PORT` 可改端口），未登录时显示登录框。页面左侧是会话列表，同一浏览器保持同一会话；用户、会话、消息与任务事件存在 `app.sqlite`，分析数据仍从只读的 `data.sqlite` 查询。

- 纯取数任务完成后只展示总结摘要与数据表格，执行计划、进度与 SQL 不留在页面上。
- 分析任务需要确认目标时，页面展示候选目标按钮和自定义输入框；确认期间任务线程释放，不占用后台资源。
- 执行进度通过 SSE 实时推送；关闭页面会在步骤边界暂停，重进后从断点继续；也可随时取消任务。
- 图表在页面内用 echarts 渲染；分析报告保存到 `reports/<用户 ID>/`，周报/月报的 PPTX 与 PDF 同样落在该目录，均可在回答下方直接下载。
- 服务重启后，上次运行中的任务标记为 `interrupted`，页面提示重新提问（运行态不做跨进程恢复）。

主要接口：

| 接口 | 说明 |
| --- | --- |
| `POST /api/login` | 用户名密码登录，写入签名 Cookie |
| `POST /api/logout` | 退出登录 |
| `GET /api/me` | 当前登录用户，未登录返回 401 |
| `GET /api/prefs` | 读取当前用户的默认时间范围、时间粒度与金额单位 |
| `POST /api/prefs` | 按字段写入默认偏好，传空字符串表示清除 |
| `POST /api/ask` | 提交问题，返回 `job_id` 与 `session_id` |
| `GET /api/jobs/<job_id>` | 按游标拉取任务事件与进度 |
| `GET /api/jobs/<job_id>/stream` | SSE 推送任务事件，支持 `cursor` 断线续传 |
| `POST /api/jobs/<job_id>/goal` | 提交分析目标 |
| `POST /api/jobs/<job_id>/pause` | 暂停任务 |
| `POST /api/jobs/<job_id>/resume` | 恢复任务 |
| `POST /api/jobs/<job_id>/cancel` | 取消任务 |
| `GET /api/sessions` | 会话列表 |
| `GET /api/sessions/<session_id>` | 会话问答明细 |
| `GET /api/reports/<name>` | 下载本人的报告 |

除登录接口外，所有 `/api/*` 都需要登录；会话、任务与报告按用户隔离，越权访问返回 403。

### 3. 容器部署

镜像基于 `python:3.12-slim`，预装中文字体与 Playwright 的 Chromium，容器内可直接生成周报/月报 PDF：

```powershell
Copy-Item .env.example .env    # 填写 SECRET_KEY 与 AGICTO_API_KEY
docker compose up -d --build
```

服务映射到宿主机 `http://127.0.0.1:5000`。容器内通过环境变量控制运行方式（`docker-compose.yml` 已配置）：

| 变量 | 说明 |
| --- | --- |
| `WEB_HOST` / `WEB_PORT` | 监听地址与端口，容器内为 `0.0.0.0:5000` |
| `WEB_THREADS` | waitress 线程数，默认 64；每个打开的页面会占用一个 SSE 线程 |
| `WEB_AUTO_OPEN` | 启动后是否自动打开浏览器，容器内关闭 |
| `APP_DB_PATH` | 应用库路径，指向命名卷 `/app/state/app.sqlite` |
| `REPORT_DIR` | 报告目录，指向挂载的 `/app/reports` |

挂载与数据：应用库放命名卷 `app_state`，避免在 Windows 上直接挂载 SQLite 文件；报告落到宿主机 `./reports`；业务库 `./data.sqlite` 挂载进容器，查询只读但可补齐索引。首次使用同样需要预置账号：

```powershell
docker compose exec app python performance_assistant_web.py --create-user alice
```

### 4. 周报/月报命令行

Web 版之外的独立流水线入口，先取快照再生成报告：

```powershell
python weekly_month_report/pipeline/fetch_snapshot.py --start 2026-09-21 --end 2026-09-27 --out-dir tmp_week
python weekly_month_report/run_week_report.py --snapshot tmp_week/week_2026-09-21_2026-09-27/raw.json --out-dir tmp_week
```

月报把 `fetch_snapshot.py` 换成 `pipeline/build_month_snapshot.py`，后续入口换成 `run_month_report.py`。所有产物写到 `--out-dir`，包含分析 JSON、版面 JSON、PPTX、HTML/PDF 与校验结果。

## 执行流程

`assistant_core.py` 用步骤状态机执行，Web 入口直接复用：

```
classify → retrieve → [analyze] → [chart] → [report] → 汇总回答
```

- `classify`：规则关键词优先，未命中时调模型判断需求类型并生成任务列表。
- `retrieve`：调用 `nl2sql.ask` 取数，金额列换算成万元；失败时带上错误信息重试一次。
- `analyze`：三组调用完成八步分析，组间可暂停；报告写入 `reports/<用户 ID>/`。
- `chart`：按需选择指标列，生成 echarts 配置。
- `report`：解析周/月区间，在临时工作目录调用 `weekly_month_report` 流水线，只把最终 PPTX/PDF 复制到用户报告目录。
- 汇总：按优先级给出最终回答（错误提示 > 报告文件 > 分析报告 > 图表数量 > 数据行数）。

`Job` 保存 `state`、`cursor`、`paused`、`wait`；`run_until_block(job, llm, ask_fn)` 遇到暂停或等待确认即返回，入口提交答案或恢复后从同一游标继续，已完成的步骤不重跑。任务状态只在内存，服务重启后不恢复。

## 数据与指标口径

数据库 `data.sqlite` 含两张表：

- **过程数据_员工过程**：每名员工每天一行，覆盖 2024-01-01 至 2026-09-30，工号格式 `N0201xx`，共 28 名员工。字段为「触碰率」「渗透率」「电话码」。
  - 约 30.87% 的行三列同时为空（未出勤 / 无数据日），基于过程数据的分析必须先过滤这些行，否则会低估员工表现。
  - 月度指标取月均值：分子为当月累加，分母为当月该指标大于 0 且非空的行数，不能先按天求平均再平均。
  - 注意「渗透率」均值 2.399，是次数 / 户数类指标，不是比率。
- **结果指标汇总_员工业绩**：一行一案件，案件号已脱敏，共 52404 件，「是否回收」为「是」14812 件。
  - 「出催金额」只在「是否回收 = 是」的案件上有值，查询回收金额需加过滤条件。
  - 两张表工号一致，可按工号关联；过程表一行一员工一天、业绩表一行一案件，按日期直接关联会扇出。
- **回收率口径**：回收率 = 回收金额 / 总期初金额，即 `SUM(出催金额) / SUM(期初金额)`。分母为全部案件的期初金额合计，不能加「是否回收 = 是」过滤。整体金额回收率约 27.6%。

以上口径同时写入 `nl2sql.py` 的 `BUSINESS_DOCS` 与指标注册表，模型只选择指标 key，公式由代码执行。

## 评估

`eval/` 提供两套评估流程，用例与模型调用分离，可重复跑分：

**NL2SQL 黄金集**

- `test_cases.py`：100 条覆盖全年、整月、季度、半年/区间/截至、过程数据、两表关联与连续追问的用例，每条包含 `question`、`key_columns` 与 `reference_sql`。
- `_validate_sql.py`：批量验证 `reference_sql` 能在 `data.sqlite` 上执行，先排除数据集本身的错误。
- `create_dataset.py`：把用例同步到 LangSmith dataset，上传 `reference_sql` 与 `key_columns`；已有 dataset 原地更新，保留历史实验关联。
- `run_eval.py`：执行评估，输出 `sql_execution_match`（结果比对）与 `sql_structure_check`（业务口径检查），并打印未通过用例。
- `show_failures.py`：导出最近两次实验的未通过用例，按执行失败、数据集错误、列数/行数不同、别名、精度等类别统计，用于区分评估器误判与模型真实错误。
- `local_replay.py`：本地回放，支持规则链路与真实模型两种模式，不依赖 LangSmith；`tests/golden` 直接复用。
- `evaluators.py`：结果比对只比较用例声明的 `key_columns`，列别名按整列取值自动匹配，数值按 6 位小数比较，行数严格相等；参考 SQL 执行失败单独标记为数据集错误，不计入模型分。

**任务级 Agent 评估**

- `run_agent_eval.py`：端到端跑真实模型，检查交付、路由正确性、可核验性与回答有用性，统计模型调用次数与 token，汇总输出到 `eval/agent_report.json`。
- `agent_cases.py` / `agent_evaluators.py`：任务级用例与评估器。

```powershell
python eval/_validate_sql.py            # 校验参考 SQL 可执行
python eval/create_dataset.py           # 同步用例到 dataset
python eval/run_eval.py                 # 跑 NL2SQL 评估
python eval/show_failures.py            # 导出并分类未通过用例
python eval/run_agent_eval.py --limit 5 # 任务级评估（可加 --validate 只校验用例）
```

数据集名称默认 `NL2SQL-Benchmark`，可通过 `DATASET_NAME` 环境变量覆盖；评估上报的项目由 `LANGCHAIN_PROJECT` 指定。`eval/*.log` 与 `eval/*report*.json` 属于本地产物，不进入版本库。

## 测试

测试按层次组织，默认全部离线运行，不调用模型、不访问网络：

- `tests/unit`：纯函数与核心规则。
- `tests/integration`：规范生成、取数链路、应用库与 Web 路由。
- `tests/golden`（L3）：黄金集本地回放，默认只做数据集自检与规则回放。
- `tests/smoke`（L4）：真实模型端到端冒烟，验证链路能通、能交付结果。

```powershell
python -m pytest            # 默认离线回归
python -m pytest --cov=assistant_core --cov=nl2sql --cov=app_db --cov=performance_assistant_web --cov=config --cov=eval --cov-report=term-missing
```

需要真实模型时显式开启对应层次：

```powershell
$env:AGICTO_API_KEY = "你的 Key"
$env:L3_LIVE = "1"          # L3 真实模型回放
python -m pytest tests/golden -q

$env:L4_SMOKE = "1"         # L4 端到端冒烟
python -m pytest tests/smoke -q
```

CI 见 `.github/workflows/tests.yml`：跑全量测试并统计覆盖率，整体低于 85% 或分模块低于各自底线时失败。

## 注意事项

- Windows 控制台默认编码不是 UTF-8，取数入口会自动 `reconfigure` 为 UTF-8，避免中文乱码。
- 取数失败会在最终回答中给出提示，不会中断对话循环，可换问法或补充时间范围重试。
- 流式输出兼容服务端推送的空 choices 分片，避免报告生成阶段偶发 `list index out of range`。
- 周报/月报依赖 Chromium 渲染 PDF；未安装浏览器时报告步骤会报错，按上文执行 `python -m playwright install chromium`。
