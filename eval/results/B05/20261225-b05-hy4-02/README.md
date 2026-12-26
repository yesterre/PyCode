# B05 系统端到端真实问答

运行 `20261225-b05-hy4-02`，已完成 4 个正式配置冒烟、16 个补充题任务和 48 个四库任务。业务代码以 `7341abe7cba8d7a050cf44b7806dd45b96403e25` 为基线，模型为腾讯云 `hy4`。Python 客户端只调用 PyCode 提问与结果接口。问题经独立 PostgreSQL、Redis、Celery Worker 执行，真实供应商请求由 Worker 发出。评测侧采集供应商用量且不设置输出 Token 上限。[运行清单](manifest.json) · [机器可读结果](summary.json)

## 试题与执行条件

- 四库正式留出题沿用清单中的 Flask、pytest、SQLFluff、xarray 各前 6 道原题，不附加目标文件；每题跑 Auto 与 Always Agent。执行前由单一 Codex 评审对照固定源码冻结了 24 题的必要事实与证据范围。
- 新增 8 道中文业务题，围绕当前文件解释、符号定位、上下文行为、项目入口和缺失文件。离线预检中 6 道应保留 Fast，2 道应从 Fast 升级至 Agent。Auto 按系统规则路由，Always Agent 只经隔离 API 的评测开关强制。两种策略均使用真实 Worker、工具和结果写回。
- 通过正常建库入口为固定源码建立测试快照，开启关键词及静态图谱，关闭 Embedding 和跨题记忆。源码获取使用 B01 固定快照夹具，其中 PyCode 采用当时冻结的 Python 文件子集。不执行目标仓库测试或依赖安装。每个配对共用同一源码提交和快照；不同项目可并行，同一项目依次执行。
- Worker 有 4 个执行槽。运行时上限 900 秒，最多 10 个 Agent 回合和 24 次模型调用，单次模型读取超时 300 秒，SDK 自动重试为 0。此处的任务和时间限制与模型输出 Token 上限分开。

## 默认推理与正式配置

先在 `hy4` 默认配置下发起已有开发题和 Fast 探针。默认 Fast 探针已成功经测试系统写回答案，端到端约 274 秒。另两条已启动的 Agent 试验在切换配置时停止发出新的模型请求，并收敛为失败；第四条未启动。保留这批记录用于描述默认配置的首轮开销，后续用同一 `hy4` 的 `no_think` 档位重做完整冒烟并测量正式组。档位只作用于隔离 Worker。两个档位的结果独立汇总。[腾讯云 Hy4 推理配置说明](https://cloud.tencent.com/document/product/1823/131208)

`no_think` 下，4 个真实冒烟任务均取得非空正文且数据库进入完成终态。28 次模型请求的供应商用量均可核对。

| 用例 | 策略 | 实际路由 | 真实请求数 | API 提交到终态（秒） |
|---|---|---|---:|---:|
| Flask 开发题 | Auto | Agent | 9 | 113.39 |
| Flask 开发题 | Always Agent | Agent | 10 | 124.96 |
| PyCode 文件解释 | Always Agent | Agent | 8 | 143.38 |
| PyCode 文件解释 | Auto | Fast | 1 | 153.65 |

该 Fast 探针只用一次模型请求，但输出了 5,614 Token，单次生成约 132 秒，端到端耗时略高于同题 Agent。请求次数和端到端耗时需分别观察。冒烟只用于确认真实链路和就绪条件，生成答案的评分以正式题和补充题为主。

## 补充题的 Fast 路径

六道面向明确文件目标的题中，Auto 的初始和最终策略均为 Fast，两组都完成了六次问答。

| 同一组六题 | 真实生成请求 | 输入 Token | 输出 Token | 端到端耗时中位数（秒） |
|---|---:|---:|---:|---:|
| Auto | 6 | 17,668 | 3,333 | 24.3 |
| Always Agent | 23 | 147,982 | 7,327 | 55.7 |

在这六道固定文件题上，两个策略都答全了预先标注的必要事实，并给出了能支持结论的源码依据。Auto 的模型请求少了约 **74%**，端到端耗时中位数从 **55.7 秒**降到 **24.3 秒**。这些结果描述明确目标的单文件问题，包含模型和系统执行时间。

两个证据不足探针均从 Fast 升级至 Agent，数据库最终记录失败。宽泛入口题的 Fast 预检报 `budget_limited`，进入 Agent 后未生成合格终态。Always Agent 返回了正文，但只列候选入口，漏掉了实际 CLI 入口。缺失文件题报告 `evidence_empty` 和 `relations_unconfirmed`，两组均以失败终态结束。八道补充题的配对盲评为 6 题两组均成功、2 题两组均未成功。本轮验证了升级能够触发，也观察到升级后仍可能得不到有用答案。

## 四库正式问答

两批各 24 个任务都已到达终态。48 个任务中有 27 个返回正文，24 个答全冻结的必要事实且无关键错误。首批 24 个任务有 9 个返回正文、9 个通过内容评分；第二批有 18 个返回正文、15 个通过。单一 Codex 评审隐藏策略和耗时后核对正文与源码，引用统计采用答案级关键结论支持口径，尚无独立人工复核。

| 策略 | 有正文 | 内容评分成功 | 真实生成请求 | 端到端耗时中位数（秒） | 按已知用量估算的目录价／成功题（元） |
|---|---:|---:|---:|---:|---:|
| Auto | 12/24 | 11/24 | 190 | 127.5 | 2.17 |
| Always Agent | 15/24 | 13/24 | 192 | 111.3 | 1.84 |

24 道公开原题的 Auto 都直接走 Agent。逐题对照为两组都成功 8 题、仅 Auto 成功 3 题、仅 Always Agent 成功 5 题、两组都未成功 8 题。Auto 减 Always Agent 的成功率差为 **−8.3 个百分点**，按仓库分层配对重采样 2,000 次得到的 95% 区间为 **[−29.2, +16.7] 个百分点**。该样本未覆盖 Fast，也无法确认 Auto 有成本或质量优势。四库有正文的任务数分别为 Flask 9/12、pytest 9/12、SQLFluff 6/12、xarray 3/12。

21 个正式执行失败中，Trace 有 9 个明确为 `required_tool_failed`，另 12 个只给出通用 `agent_run_failed`。另外三份虽返回正文但未达评分条件，其中一份引用了不对应的 Flask 子域名用例，两份把 pytest 目标赋值行误报为下一行。源码引用与任务终态分别计分。

目录价格按每百万输入 6 元、缓存命中输入 0.3 元、输出 18 元换算，未计活动折扣。Always Agent 有一次 HTTP 503 缺少用量，估算只使用可核对的请求。实际扣费以供应商账单为准。[腾讯云 TokenHub 模型价格](https://cloud.tencent.com/document/product/1823/130055)

## 执行对账

隔离数据库保存了 71 个 `hy4` 问答任务，其中 3 个是默认档位探针。活动任务、活动运行、未关联运行、任务与运行的状态或快照不一致均为 **0**。供应商请求共 **464 次**，其中 463 次返回 HTTP 200，1 次返回 HTTP 503。请求记录中设置输出 Token 上限的次数为 **0**，Embedding 请求为 **0**。完成核对后停止本轮隔离容器，保留测试卷和原始收据。

## 复现与材料

准备 B01 固定源码、已有本地镜像和配置为 `hy4` 的 `.env`。使用新编号准备独立栈。`prepare` 和 `seed` 分别准备测评输入和静态快照。其后的问答阶段会发出真实模型请求。正式批次需要在原始结果区先冻结 24 道题的必要事实和源码锚点。

```powershell
$py = '.venv/Scripts/python.exe'
$run = 'b05-system-replay-01'
$private = "tests/benchmarks/B05/$run"
& $py -B -X utf8 eval/tools/b05_system_run.py --run $run --reasoning no_think prepare
docker compose --env-file "$private/empty.env" -f "$private/compose.json" up -d --wait backend worker beat
docker compose --env-file "$private/empty.env" -f "$private/compose.json" run --rm --no-deps runner seed
docker compose --env-file "$private/empty.env" -f "$private/compose.json" run --rm --no-deps runner smoke-main
docker compose --env-file "$private/empty.env" -f "$private/compose.json" run --rm --no-deps runner supplement
```

正式批次在同一环境中依次运行 `runner batch1`、`runner batch2`；`runner audit` 只进行数据库终态核对。在宿主机执行 `b05_system_run.py --run <编号> summary` 可从收据重算指标。`b05_review.py --run <编号> packets` 生成盲评输入，`aggregate` 汇总人工核查结果。原始题文、参考答案、问答内容、逐次请求和复核表保留在 Git 忽略的本地运行目录。
