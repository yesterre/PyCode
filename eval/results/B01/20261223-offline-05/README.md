# B01 离线复核与四仓库静态索引

2026-12-23 · v3.0 · 运行编号 `20261223-offline-05` · [评测入口](../../../README.md) · [环境与版本](manifest.json) · [机器可读结果](summary.json) · [首次离线核验](../20261223-offline-03/README.md)

**可提交离线复核。** 4/4 库的固定源码、基础索引、图谱和分块均通过校验，122 项定向测试通过。真实 Embedding、真实 LLM、业务服务运行验证及正式计分均未执行。实际付费调用 0 次。人工证据尚未冻结，**本轮止于 B01**。

| 状态 | 结论 |
|---|---|
| 通过 | 192 条问答、88 对执行与评分记录、968 个 Python 文件、4 个索引回读。历史摘要除运行编号外一致 |
| 异常 | 沙箱临时目录权限和自测扫描分母各导致一次准备失败，已重试。模拟检索存在图谱和预算降级，Flask 影响分析选中 0 条 |
| 待复核 | 88 份标注工作表，至少 29 份需二次核查。当前 0 份经人工确认 |
| 未测 | 真实服务维度及账单、语义就绪、在线隔离、Worker 终态、正常 Agent 上下文、检索与回答质量、吞吐和可靠性 |

## 目的、版本与数据

验证公开题能否绑定指定源码，生产静态引擎能否完整处理这些文件，向量分支能否被观察，以及后续需要多少付费输入。仅验证单次兼容性。不运行外部项目代码，不安装其依赖，不做检索消融、预热、复用或重复压测。

- PyCode HEAD 为 `7341abe7cba8d7a050cf44b7806dd45b96403e25`，与[计划](../../../protocol/PyCode_综合量化评测与性能压测计划.md)一致。工作区原有根忽略规则修改和未跟踪执行包，根评测目录为空。按包中路径复制基线，原包与历史文件保留。应用、既有测试和基准实现未改。
- 使用 Peng 等人的 [SWE-QA-Bench 固定版](https://github.com/peng-weihan/SWE-QA-Bench/tree/c13deac7a0d99b0ca2e593e004c4739475785b08)（Apache-2.0）和[抽样清单](../../../protocol/PyCode_SWE-QA_抽样清单_v1.json)。只取四个分仓 JSONL，项目源码分别适用原许可。源码、题文、答案、标注、逐项证据和运行日志仅在私有目录。四库是兼容性子集，不代表全量题库或官方排名。
- Windows 11 x64，12 逻辑 CPU，16 GiB RAM，Python 3.12.9，pytest 9.0.3，Git 2.54.0.windows.1。使用现有虚拟环境，`pip check` 通过。Docker 客户端与引擎 29.10.1，Compose 5.8.1，引擎报告 12 CPU、8,169,078,784 字节内存。已核对工具与依赖版本，详见清单。

## 题库与评分隔离

题库和四个源码提交均经 Git 浅获取，5/5 通过 `git fsck --strict`。核对上游提交映射、完整 FETCH_HEAD、4 个原始 blob 和最大题长。按原始行号和种子 `pycode-bench-v1` 重算 SHA-256 排序，四库各 48 条、均非空，各按 2/8/12/26 拆分。共 **8 开发、32 检索留出、48 问答留出、104 备用**。大小写与空白规范化后 192 个不同问题。非备用跨组 2,176 对的字符序列相似度 ≥0.85 有 0 对，语义近重复仍待人审。未替补、未调整抽样、未用留出题调试或评分。

- 对回上游的 88 条执行记录仅含 ID、仓库、提交、原题和分组，评分引用 88 条一一配对。未检出完整参考答案嵌入问题。执行目录中没有备用题、答案或标注。源码树内文件与 Git 原始清单一致。将来应仅挂载每次目标源码，向模型仅传当次原题。目录分离不能保证运行时权限隔离。
- 评分端独立扫描固定源码 AST，核对参考材料中出现的文件、符号和行号，保存文件与区间摘要。86 题有可解析文件指向，87 题有候选位置，共 504 处。16 题含歧义文件名、未解析路径或缺位置等情况，不能据此判定版本错误。用 `SHA256(seed + "|review|" + id)` 升序抽取 18/88，再并入全部标记题，共 29 份最低复查队列。新增疑点一律追加。
- 另按源码为 8 道开发题起草 32 个事实及对应区间、反例与保留条件，仅在评分区。**候选位置和草稿均未获人工认可。** 部分题涉及运行时成本、外部类型行为或假设性改动，需区分静态可证事实和推断。80 道留出题仍需独立拆解必要事实，逐题核查版本适用性。按计划 §2.3 盲标，每个必要单元独立计数，替代位置满足一个即可。按提交、相对路径、符号、最小行区间和源码摘要核对。争议裁定和补题日志冻结前不计分。

## 静态构建与输入量

先用生产 Git 树校验器拒绝异常模式和保留路径。以 `git cat-file --batch` 逐文件导出原始字节，不含 Git 元数据，文件设为只读。建库前后检查完整清单和逐文件 SHA-256，未发现符号链接、子模块、根目录保留产物或额外文件。按生产扫描范围做 UTF-8-SIG 读取和 Python 3.12 AST 检查。使用固定提交和确定性测试 UUID 绑定 `PyCodeEngine.index`，生成索引、Graph v4、Chunk v1，再用生产加载器及 `RetrievalContext.create` 校验绑定和重构文本。四库**解析失败均为 0**。

| 仓库与提交前缀 | Git 文件 | 扫描 / 解析 | Chunk | 输入段 | 输入字符 | 批次 | 引擎单次秒数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Flask · 85c5d93 | 234 | 83 / 83 | 3,063 | 3,109 | 611,584 | 49 | 6.372 |
| pytest · 5989efe | 618 | 260 / 260 | 12,356 | 12,598 | 3,477,825 | 197 | 40.984 |
| SQLFluff · db9801b | 5,050 | 392 / 392 | 8,096 | 9,127 | 4,739,881 | 143 | 101.601 |
| xarray · 40119bf | 426 | 233 / 233 | 17,329 | 18,463 | 6,763,728 | 289 | 152.120 |
| **合计** | **6,328** | **968 / 968** | **40,844** | **43,297** | **15,593,018** | **678** | — |

时间只覆盖一次引擎调用及其写盘，不含网络、预检、回读或向量化。期间有其他校验并行运行，不用于比较性能。文件清单摘要按路径到原始文件 SHA-256 的字典排序、紧凑 JSON 编码后再取 SHA-256。完整提交、树、清单、Chunk 摘要和预期语义指纹见 [summary.json](summary.json)。指纹包括测试绑定、Chunk 文件字节和配置，实际快照 ID 或换行差异会改变指纹。此处只证明本地基础产物可读，未发布业务快照或真实语义索引。

## 检索配置和离线链路

通过配置类读取本地文件并核对进程优先级。Compose 解析出的 backend、worker 与文件一致。Embedding 启用，Tencent TokenHub `kinfra-text-embedding-0.6b`，配置映射为 1,024 维，最大 1,800 字符，批量 64，超时 60 秒，重试 2 次。检索为 Hybrid，向量 Top-K 6，证据预算 131,072，图谱双向、深度 2、32 节点、128 次边检查。每用户活跃任务上限 4。运行中进程和返回维度未经验证。

1. **复跑。** 原脚本的两个合成文件和四个探针全部复现。普通查询模拟向量入选并进入 Fast 提示词，精确符号和结构化影响分析跳过，故障返回 `vector_provider_failed` 并保留源码。历史三份测试 66 通过、0 失败，3.49 秒。补跑 Embedding 模拟传输测试 56 通过、0 失败，15.06 秒，覆盖分段、响应、usage 缺失与重试。
2. **路由。** 8/8 开发题无显式目标，初始均为 `default_agent`。PyCode 固定提交的 348 个跟踪 Python 路径中，扫描器按既有规则忽略 1 个 node_modules 夹具，实际扫描 347。入口题 Fast 预检选 5、弃 15，因 `budget_limited` 升为 Agent。单文件解释题选 1、弃 0，继续 Fast。只验证预检及策略变更。
3. **实库模拟。** 另在 Flask 和 SQLFluff 的私有副本上复用测试用 8 维确定性替身，分别写入和回读 3,109 与 9,127 行模拟向量，按分段余弦搜索。强制调用 Fast 核心和固定回答替身，观察提示词。下表中“入选”只统计带向量来源的证据，“可见”要求片段出现在实际交给替身的提示词中。其余 4 道开发题只复跑初始路由。

| 场景 | 向量尝试 / 返回 / 入选 / 可见 | 总证据 | 观察 |
|---|---:|---:|---|
| SQLFluff 开发 40 | 1 / 6 / 3 / 3 | 6 | 普通自然语言原题，图谱及证据预算有降级 |
| SQLFluff 开发 48 | 0 / 0 / 0 / 0 | 4 | 精确符号跳过 |
| Flask 开发 08、40 | 各 0 / 0 / 0 / 0 | 6、4 | 普通英文词也可与库内符号同名，触发跳过 |
| Flask 自建普通查询 | 1 / 6 / 5 / 5 | 6 | 图谱扩展受限、关系不确定 |
| Flask 精确符号 | 0 / 0 / 0 / 0 | 6 | 符号命中 |
| Flask 文件影响分析 | 0 / 0 / 0 / 0 | **0** | 结构化分支，候选数量和证据预算均受限 |
| 两库各一次故障 | 各 1 / 0 / 0 / 0 | 各 6 | 均报告提供商失败。Flask 保留关键词与图谱，SQLFluff 保留关键词 |
| 两库恢复 | 同各自普通查询 | 各 6 | 提示词摘要与故障前相同 |

11 次实库模拟中有 6 次应走向量，2 次为主动注入的失败，另外 5 次按规则跳过。所有检索状态均为 `degraded`，诊断包含图谱扩展、未知关系、候选或证据预算限制。不能把全部降级归因于向量服务。11 次替身均返回 `final`，包含零证据案例。该终态只覆盖核心执行器，未验证线上任务成功或引用正确性。

## 环境与异常

- 现有脚本按用途盘点。A01a 提供生产引擎建库口径，A01b 的三个固定输入需显式启用真实服务，本轮未调用。A02 用模拟向量，A07 复用既存答题材料做工程对照，Q-T03 做离线证据核对，F-T05 复用已复核调用点，B14 依赖真实 HTTP、测试数据库和 Redis，索引消费者为单线程。本轮未运行这些其他阶段的基准。
- 只读检查 Docker 引擎与 Compose 配置。默认声明 PostgreSQL 16 Alpine、Redis 7 Alpine，API 和 Worker 同镜像。用不含业务凭据的独立配置做静态解析，验证独立项目、网络、卷、测试库及 Redis 服务，测试端口 28001/28002 与默认配置不重叠。队列名固定为 `pycode`，须由独立 Redis 隔离。未启动容器，未核实端口空闲、运行镜像、Worker 池、实际队列、数据库或快照。仅用于解析的配置不能直接用于部署。
- 首次 Git HTTPS 和 Docker 管道访问受沙箱限制，获准后按固定提交下载、只读查询引擎。首轮私有尝试 04 的临时目录报 WinError 5，未计成绩。另建 05 重跑成功。PyCode 自测首次分母漏掉扫描器排除规则，仅修正评测工具并单独重试。保留失败日志。未更改生产代码、检索规则、阈值或模型。
- 私有目录内设置 pytest 收集排除规则，避免常规递归发现第三方测试。Git 可见范围只包含评测材料与私有区的忽略规则。复核了新旧摘要、历史文件字节、工具摘要、相对链接和拟公开文件中的敏感内容。公开结果未包含第三方源码或完整题文。

## 费用与后续条件

按 [腾讯云 TokenHub 公开目录价](https://cloud.tencent.com/document/product/1823/130055)（2026-12-23 核对，人民币/百万 Token）演算。Embedding 文本输入 0.5 元，配置中的 Hy3 普通输入 1 元、缓存命中 0.25 元、输出 4 元。计费区域、优惠和模型版本应在开跑前重新确认。**以下是假设情景，没有实测 Token 和账单。**

- 生产 `prepare_inputs` 在每段加入前缀，按字符预算和换行切分。实测合计 15,595,671 个 UTF-8 字节。按库分别上取整后相加得到 **678 个首建批次**。每批至多重试两次，单轮至多 2,034 次传输尝试，不含任务重放。若每 Token 恰为 2、3、4 字符，首建分别约 3.90、2.60、1.95 元。该换算只展示敏感性，不是价格上限。实际按服务 usage 结算。
- 最小真实核验可先用 Flask，49 批建库加 1 次确实触发的查询，另选 A01b 三段合一批则为 51 次。后续 32 道检索题共享同题查询向量时预计 32 次，生产回放另计 0–32 次。精确跳过、重试和 Agent 工具查询单列。
- 英文 48 题 × 3 策略为 144 组，另计划中文 16 题 × 3 为 48 组。开发试跑至多另加 24 组。按 Fast 一次、Agent 和 Auto 各至多 16 次模型调用及 8 次查询估算，正式 64 题至多 2,112 次逻辑生成和 1,088 次查询，开发另计 264 和 136 次。按 Fast 最多一次查询、每组单次执行计算。LLM 客户端允许重试一次，逻辑生成数翻倍为传输尝试上界，不含重放、评审等额外任务。
- 示例假设每题三策略各生成 1、4、4 次，每次 10,000 普通输入和 1,000 输出 Token，无缓存与重试。正式 576 次约 8.06 元，开发 72 次约 1.01 元。总费用公式为 `(0.5 × 向量输入 + 普通生成输入 + 0.25 × 命中缓存输入 + 4 × 生成输出) / 1,000,000` 元，输入按是否命中拆开，不重复相加。
- 调用审计仍有缺口。Embedding 适配器能汇总可选 usage，但构建器未保留每批计费明细。LLM 适配器返回文本，Trace 有阶段和耗时，预算计逻辑调用，未完整保留响应 usage 和逐次传输重试。付费前需确认预算、单次输出上限、逐请求预留及缺失 usage 时停发机制，在隔离环境验证模型和语义指纹。当前无付费授权。离线材料可用于下一阶段准备，正式计分和真实服务验收仍需复核。

## 复现

在同一提交、Python 3.12.9 及已安装项目开发和后端依赖的环境中执行。准备本机私有配置，使用[清单](manifest.json)中的非敏感参数。本次使用原运行包中的 `b01_offline.py`。下面给出使用新编号的 PowerShell 步骤，只有获取固定 Git 对象需要网络。工具不会发起真实模型请求。使用具备正常临时目录权限的会话，遇任一步失败先检查私有日志。

```powershell
$ErrorActionPreference = 'Stop'
$py = '.venv/Scripts/python.exe'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTHON_DOTENV_DISABLED = '1'
$m = Get-Content -Encoding UTF8 -Raw eval/protocol/*.json | ConvertFrom-Json
$run = 'offline-review-01'
$sources = "$run-sources"
$base = 'tests/benchmarks/B01'
$src = "$base/$sources"
if ((git rev-parse HEAD) -ne $m.pycode_reference) { throw 'HEAD mismatch' }
git check-ignore -v tests/benchmarks/B01/check/summary.json
if ($LASTEXITCODE -ne 0) { throw 'Check private ignore rules' }
if ((Test-Path $src) -or (Test-Path "$base/$run")) { throw 'Use fresh IDs' }
New-Item -ItemType Directory -Path $src | Out-Null
if (!(Test-Path "$base/conftest.py")) {
    Set-Content -Encoding ASCII -Path "$base/conftest.py" -Value 'collect_ignore_glob = ["*"]'
}
$env:TEMP = (Resolve-Path $src).Path
$env:TMP = $env:TEMP
$dataset = @{repo=$m.benchmark_repo; source_commit=$m.benchmark_commit}
foreach ($r in @($dataset) + $m.repositories) {
    $n = $r.repo.Split('/')[-1]
    if ($r.repo -eq $m.benchmark_repo) { $n = 'dataset' }
    git init -q "$src/$n"
    git -C "$src/$n" -c credential.helper= fetch --depth=1 --no-tags "https://github.com/$($r.repo).git" $r.source_commit
    if ($LASTEXITCODE -ne 0) { throw 'Fetch failed' }
    git -C "$src/$n" fsck --strict --no-dangling --no-reflogs FETCH_HEAD
    if ($LASTEXITCODE -ne 0) { throw 'fsck failed' }
}
git -C "$src/dataset" -c core.autocrlf=false checkout FETCH_HEAD -- Benchmark/flask.jsonl Benchmark/pytest.jsonl Benchmark/sqlfluff.jsonl Benchmark/xarray.jsonl repo_commit.txt
& $py -B -m pip check
& $py -B eval/tools/b01_offline.py --dataset "$src/dataset" --run $run
& $py -B -m pytest -q -p no:cacheprovider --basetemp="$src/pytest-core" tests/test_a02b_hybrid_retrieval.py tests/test_a02b_vector_retrieval.py tests/test_a04_preflight.py
& $py -B -m pytest -q -p no:cacheprovider tests/test_embedding.py
& $py -B eval/tools/b01_index.py --run $run --sources $sources
& $py -B eval/tools/b01_review.py --run $run --sources $sources
& $py -B eval/tools/b01_trace.py --run $run --repo flask
& $py -B eval/tools/b01_trace.py --run $run --repo sqlfluff
& $py -B eval/tools/b01_compose.py --run $run
& $py -B eval/tools/b01_summary.py --run $run
```

若本地已有五个固定浅仓库，可复用未变动的来源目录并从题库检出步骤开始。运行编号、耗时及环境相关摘要可变。汇总脚本从私有逐段收据重算数量并检查产物摘要，输出不含原题和代码的 JSON。人工标注草稿不由汇总工具生成。仅将复核后的摘要、环境清单和本页放入新的公开目录，原始文件保持私有。
