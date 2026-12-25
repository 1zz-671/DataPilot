# DataPilot Agent · 电商数据问答评测

同一笔订单退款两次，为什么净额会比实付金额还大？[本地评测报告](outputs/rules.md) 展示了一个可复现的例子。模拟订单 2 实付 100 元，分别退 10 元和 15 元。直接关联两条退款记录后，错误的聚合会得到 175 元。正确净额为 75 元。

## V1.3 裁判验证与双人盲评

双击 `start-dashboard.cmd` 后打开 [裁判验证](http://127.0.0.1:8011/#audit)。也可直接查看 [实验报告](docs/v1.3-results.md) 和 [脱敏逐条投票](docs/v1.3-metrics.json)。

从 V1.2 的 630 条回答中选取 72 条，另构造 12 条金额相差一分钱的对照。每条由另外两个模型评审，共 168 次。原始回答中双裁判一致 60/72，与规则一致 132/144。样本刻意覆盖失败场景，尚无完整人工双标，不能据此推断线上准确率。

演示时打开「交叉评审」里 TT03 的「裁判分歧」记录并查看证据。系统漏掉订单筛选却碰巧答对了金额。临时库加入一笔无关支付后，系统返回 115 元，正确结果仍为 90 元。没有本地归档也能运行 `.\.venv\python.exe -X utf8 -m pytest tests/test_audit.py -k missing_order` 离线复现。

独立标注请直接进入 [盲评 A](http://127.0.0.1:8011/blind.html?seat=A) 或 [盲评 B](http://127.0.0.1:8011/blind.html?seat=B)。两人完成后再打开「人工复核」处理分歧。浏览归档、盲评、临时库验证和报告重算均不调用模型。

## V1.2 三模型提示词优化实验

双击 `start-dashboard.cmd` 启动后打开 [优化实验](http://127.0.0.1:8011/#experiment)。也可直接阅读 [实验报告](docs/v1.2-results.md) 与 [六组配对数据](docs/v1.2-metrics.json)。

基于 105 道模拟电商问答，在三种模型上对比 `suite-v0.3` 和 `suite-v1.2`，两组共 630 条模型回答。候选通过 308/315，原版通过 286/315。点击「回退」查看 4 条新增错误及其两版回答。总览仍保留标准基线，提示词版本和新建在线任务中可选择候选版本。

本机可运行 `.\.venv\python.exe -X utf8 -m datapilot.experiment --report` 离线核验并重新生成汇总。原始实验批次保存在 Git 忽略的本机目录，完整复现条件、在线调用上限和已知限制见报告。

## V1.1 工具调用与评审中心

[本机工具调用](http://127.0.0.1:8011/#trace) · [本机评审中心](http://127.0.0.1:8011/#agreement) · [复现实验与指标说明](docs/v1.1-results.md)

启动方式见下节。用工作台查看归档、标注或离线回放均不需要调用模型。工具调用页按题集、模型或实验统计 SQL 决策，点击矩阵单元格或失败原因即可追到用例。评审中心支持双人独立标注、单题 LLM 裁判与一致性分析。默认展示业务判定与严格判定的差异。裁判评审需单独勾选确认，并可能产生一次在线请求费用。

在项目根目录运行 `.\.venv\python.exe -X utf8 -m pytest` 校验后端，运行 `node --test tests/quality.test.cjs` 校验前端指标。Node 仅用于测试，启动工作台无需 npm 或外部前端服务。

## V1.0 本地评测工作台

双击 `start-dashboard.cmd`，保留终端窗口并打开 [评测总览](http://127.0.0.1:8011/)。已有服务时直接打开链接即可。也可以从项目根目录用 PowerShell 启动。

```powershell
.\.venv\python.exe -X utf8 -m uvicorn datapilot.main:app --host 127.0.0.1 --port 8011
```

新环境使用 Python 3.11 及以上版本。运行 `python -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install -e ".[dev]"` 后即可使用启动脚本。本机的 Conda 环境中解释器直接位于 `.venv\python.exe`。测试命令为 `.\.venv\python.exe -X utf8 -m pytest`。

### 从失败分析到回归验证

1. 在总览按题集或模型筛选。点击「订单筛选错误」并打开豆包 TC06，核对原始回答、实际 SQL 的筛选参数和参考 SQL。在详情底部记录根因及处理状态。
2. 在「评测任务」找到通义千问的开发集在线实验，点击「回放」，保留 75 题，取消勾选「启用退款时间检查」。确认预计 0 次 API 请求，再开始评测。
3. 从回放任务详情点击「与来源对比」。本次归档中，启用检查时通过 65/75，关闭后通过 62/75，R04、H05、DA06 从通过变为行为不符。这三题都没有说明退款时间口径。这个实验测量的是同一批模型回答经过规则处理后的系统表现，不能据此推断模型本身的能力变化。
4. 若要验证提示词改动，在「提示词版本」比较两版文本并创建新版本。新建在线任务，选择模型、版本和相同的开发集用例。确认费用提示后才会发出请求。先检查目标失败题，再复测完整开发集，避免只验修复题而忽略其他回退。留出集用于最终验证。

### 数据和使用范围

- 总览按模型和题集选取最新的完整标准在线批次，检查题库指纹、提示词正文、温度 0 和退款检查开关。不同模型版本分开统计。正确率按通过记录数除以评测记录数计算。任务列表保留子集、自定义实验和回放，均不抬高总览样本量。
- 本机现有 105 道模拟业务题、3 个模型、315 条正式记录，业务判定通过 286 条。开发集和留出集的成绩可分别查看。模型请求的延迟和费用不能直接与本地回放比较。
- 内置题库只读。「用例管理」可新增、编辑和删除自定义用例。自定义预期值由本地执行器生成，需人工复核，不能独立验证执行器本身。实验保存用例快照。历史对比只配对编号、问句、历史与预期等内容一致的记录。
- 工作台只读 `outputs/runs/` 的历史归档，新任务、分析笔记和提示词写入 `outputs/workspace/`。两者都被 Git 忽略，新克隆项目没有实测批次，需在本地恢复归档或自行评测。导出的 JSON 可能含提示词、问题和模型回答，分享前请检查内容。
- 服务供本机单用户使用，只启动一个进程，同一时间最多一个评测任务。停止任务会等待当前题结束。中途退出服务的任务会标为中断。请勿将无登录保护的工作台暴露到公网。离线回放沿用原始回答，保留格式错误，不请求模型。在线评测按服务商实际用量计费。

## V0.4 多模型同题对比

[三模型实测报告](outputs/comparison.md) · [对比程序](src/datapilot/compare.py)

千问和 DeepSeek 使用百炼北京业务空间，豆包使用火山方舟北京的独立密钥，在本机 `.env` 填写 `DATAPILOT_ARK_API_KEY`。每个模型可先试跑 1 题，再分别跑开发集和留出集。以下以 DeepSeek 为例，把 `deepseek` 换成 `qwen` 或 `doubao` 可切换模型。仅调用配置的服务，API 按实际使用计费。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.evaluate --smoke --provider deepseek
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --suite dev --provider deepseek
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --suite test --provider deepseek
```

豆包默认使用 `doubao-seed-2-0-lite-260428`。如遇方舟模型访问错误，请在同一北京项目中核对模型开通情况与密钥授权，或在本地 `.env` 的 `DATAPILOT_ARK_MODEL` 填写已经授权的豆包 Model ID 或 `ep-` 开头的接入点 ID。也支持填写 `Doubao-Seed-2.1-lite`，对应 `doubao-seed-2-1-lite-260915`。两个题集需使用相同接入点。无法核实模型单价或缓存量时，费用显示为缺计费数据。

豆包刚开通时可追加 `--wait-activation`，仅对模型未开通或找不到的响应限次重试。若批次因服务错误中止，用同一命令追加 `--resume` 复用失败题之前的全部结果，包括答错的题。响应耗时只统计最终一次请求，之前的拒绝记录见 JSON 的 `activation_errors` 和中断归档。

两个题集各有独立的 JSON 和 Markdown 结果。若某题判错，命令返回 1，完整的批次仍可参与对比。请求中断时先查看归档。运行下列命令只读本地记录，每次替换最新对比报告。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.compare qwen deepseek doubao
```

程序读取 `outputs/model.<题集>.<模型>.json`，千问也兼容此前未标模型后缀的 V0.3 文件。复评时校验题库指纹、提示词、温度、退款检查、题目和历史记录，拒绝缺题的报告。每题只计首次收到的模型回答。不同批次的网络、负载和缓存条件会影响延迟和成本，费用按响应中的用量和北京地域公开价格估算。

## V0.3 开发集与留出测试集

[首轮实验结果](docs/v0.3-results.md) · [题库与参考 SQL](src/datapilot/benchmark.py) · [题库一致性检查](tests/test_benchmark.py)

固定 105 道模拟题。开发集 75 道，包含此前使用的 21 道。留出测试集 30 道，业务歧义、时间理解、复杂查询、多轮对话和异常处理各 6 道。历史对话作为固定消息传入，只评分最终回答。开发集多轮题带一轮历史，测试集带两轮历史。每题独立调用，单题上下文不会传到下一题。

以下命令依次运行开发集、留出集、离线回放。前两条分别请求最多 75 和 30 次，使用本地模型配置。第三条只读取已有模型报告。保留首轮报告后，再在开发集调整提示词和规则。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --suite dev
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --suite test
.\.venv\python.exe -X utf8 -m datapilot.replay outputs/model.dev.json outputs/model.test.json
```

每次运行生成对应的 Markdown 与 JSON 报告，在 `outputs/runs` 按运行编号归档。回放前校验题目、对话历史和数据版本。业务查询核对计划中的月、指标、筛选、分组、排名及实际结果，澄清和范围外题核对动作、原因及是否跳过查询。报告同时保留原始计划与退款检查后的表现。命令在有失败题时以状态码 1 退出，完整结果仍会保存。

无模型配置时可用下方 pytest 命令离线校验全部 105 道题的参考答案与评分逻辑。默认规则模板的评测命令只运行最初的 15 道题。

## 在项目根目录运行

本机使用已有的 Python 3.11 环境。新环境请先启用 Python 3.11+，运行 `python -m pip install -e ".[dev]"`，再把示例中的解释器路径换成 `python`。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.evaluate
.\.venv\python.exe -m pytest
.\.venv\python.exe -m uvicorn datapilot.main:app
```

前两条命令分别生成报告和执行测试。第三条启动本地 API，可在 http://127.0.0.1:8000/docs 试用 `POST /analyze`。请求示例为 `{"question":"2026 年 9 月各地区支付销售额是多少？"}`。接口用上海当天解析“上个月”，评测固定在 2026-10-03。

## 如何判断结果

- [数据](src/datapilot/seed.sql) 存在只读的内存 SQLite 快照中。每次请求重建模拟数据，使用上海本地时间，金额按整数分存储。支付时间为空表示未支付。
- [用例](src/datapilot/cases.py) 包含需求草案的 Q01–Q10 和独立扩展的 R01–R05。支付销售额按支付时间统计，退款按发生时间统计。9 月有 7 笔支付共 395.01 元，扣除当月发生的 30 元退款后为 365.01 元。退款含 8 月订单退回的 5 元。
- [评测器](src/datapilot/evaluate.py) 先核对手算答案和单独编写的参考 SQL，再检查行为、指标、月份、筛选条件和结果。普通分组忽略顺序，排名严格比较顺序。澄清和超范围题检查原因及是否跳过查询。故障注入使用专门构造的错误 SQL，单独计分。
- 默认规划器使用有限的中文规则模板。报告 `outputs/rules.md` 展示逐题差异，`outputs/rules.json` 保存计划、参考 SQL、实际 SQL、参数、耗时和请求编号。任意题失败或故障漏检，命令返回非零退出码。

## V0.2 千问评测

[首次实测复盘](docs/v0.2-baseline.md) 记录了 15 道题中的两处偏差，包括单地区分组的评分问题和退款口径澄清失败。

[V0.2.2 对照实验](docs/v0.2.2-experiment.md) 分析了两轮提示词修改和执行前检查。原题 15 道，另有 6 道退款变体。业务评分允许单地区查询的等值标签差异，严格评分仍核对组名。

1. 在阿里云百炼选定业务空间，创建对应地域的 [API Key](https://help.aliyun.com/zh/model-studio/get-api-key)，确认可用额度。首次安装可复制 `.env.example` 为 `.env`。
2. 在本地 `.env` 填写 `DATAPILOT_MODEL_URL` 和 `DATAPILOT_MODEL_API_KEY`。百炼支持填写完整 Chat Completions 地址或以 `/compatible-mode/v1` 结尾的基础地址，程序会自动补全路径。北京地域示例见 `.env.example`，请把占位符换成实际业务空间 ID。
3. 模型名预设为 `qwen-plus`。先执行第一条命令，确认 Q01 的实付金额为 395.01 元，再决定是否执行第二条命令。试跑请求一次，完整评测另外请求至多 15 次，按服务商规则计费。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.evaluate --smoke
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model
```

模型收到的是业务规则、查询计划结构和单个问题。百炼 qwen-plus 采用非思考模式、JSON 对象输出和 temperature=0。模型生成计划，本地校验后用参数化 SQL 执行。API 的 `/analyze` 仍使用规则模板。

自 V0.2.2 起，默认在执行净额查询前检查退款时间，记录被调整的原始计划。用 `--raw` 可直接评估原始计划，`--baseline` 选择初版提示词，`--challenge` 切换到 6 道退款变体。以下第一条命令只读取已有报告，后两条各请求最多 6 次。

```powershell
.\.venv\python.exe -X utf8 -m datapilot.replay outputs/model.json outputs/model.challenge.json
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --challenge --baseline --raw
.\.venv\python.exe -X utf8 -m datapilot.evaluate --model --challenge --raw
```

离线复评会用当前代码重新执行已保存的模型计划，生成 `outputs/replay.md`。完整历史记录可把入参换成各次归档的 `report.json`。无历史记录的新环境需要先生成报告。

试跑结果见 `outputs/smoke.md`，完整运行见 `outputs/model.md`。每次运行另存到 `outputs/runs/<运行编号>/`。报告区分请求失败、格式错误、执行失败和答案偏差。遇到 HTTP 或网络错误即停止，报告列出实际请求数。格式和答案错误保留现场并继续下一题。

检查失败时，在同目录 JSON 中按题号找到 `model_response`，核对计划、实际执行 SQL 和参考 SQL。服务返回的模型名、响应编号、用量也会写入 JSON。模型报告和 `.env` 默认由 Git 忽略。

当前版本是 [MVP 草案](docs/mvp.md) 的本地评测实现。范围包括单月问数、固定维度分组、地区销售额排名和退款扩展。PostgreSQL 部署、任意日期区间与多轮交互仍是后续工作。

