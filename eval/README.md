# PyCode 评测

**2026-12-24**　B02 已完成四库建库与同提交复用、调用图、Q-T03 和 A/C 检索对照。Flask 已单独用 `4b` 完成五组检索对照。

| 阶段 | 对外结果 | 当前状态 |
|---|---|---|
| B01 环境与数据 | [本轮报告](results/B01/20261223-offline-05/README.md) · [首次离线核验](results/B01/20261223-offline-03/README.md) | 四库静态兼容性通过，模拟链路有降级，标注待复核，真实向量未测 |
| B02 索引、图谱、RAG | [静态基线](results/B02/20261223-static-01/README.md) · [四库检索](results/B02/20261224-retrieval-01/README.md) · [Flask 单库](results/B02/20261224-flask-4b-01/README.md) | 四库 A/C 各 32 题，Flask A–E 各 8 题，其他库的真实向量组待测 |
| B03 API、Worker、SSE | [本机隔离压测](results/B03/20261224-b03-01/README.md) | 五档读接口、登录、SSE 及三轮容量确认完成，真实模型请求 0 |
| B04 一致性与恢复 | [并发与故障报告](results/B04/20261224-b04-01/README.md) | 三项竞态各 100 轮、七类故障各 5 轮，遗留活动任务 0，真实模型请求 0 |
| B05 真实问答及路由 | [Hy4 系统端到端测试](results/B05/20261225-b05-hy4-02/README.md) · [早期引擎级冒烟](results/B05/20261225-b05-01/README.md) | 4 个正式配置冒烟、16 个补充题任务、48 个四库正式任务完成，隔离数据库活动任务 0 |

[完整计划](protocol/PyCode_综合量化评测与性能压测计划.md) · [固定抽样](protocol/PyCode_SWE-QA_抽样清单_v1.json) · [执行约定](RUNBOOK.md)

## 如何读这些数字

公开数据集采用 Peng 等人的 [SWE-QA](https://github.com/peng-weihan/SWE-QA-Bench/tree/c13deac7a0d99b0ca2e593e004c4739475785b08)，数据源许可为 Apache-2.0。这里只发布题号、校验值、测试方法和脱敏统计。原题、参考答案与各仓库源码按各自来源获取。公开子集、项目自建题和模拟负载分开报告。不同版本、不同模型和不同负载曲线禁止拼成一份最优成绩。

## 目录约定

- `eval/protocol/` 保存可复现计划、抽样清单和后续评分规则。原计划中的 docs_v3.0 路径只作历史参考，公开报告一律放入 eval，因为项目忽略了 docs_eval 和 docs_v3.0。
- `eval/tools/` 保存可复用的执行和检查脚本。原有 `scripts/benchmarks/` 继续保留。
- `eval/results/Bxx/<run-id>/` 按阶段、运行编号存放对外材料。每轮有 README.md、manifest.json、summary.json，必要时加脱敏 samples.csv、图表或失败分类。新增运行目录，不覆盖旧数据。
- `tests/benchmarks/Bxx/<run-id>/` 只放私有运行产物。依赖独立 .gitignore，不提交原始数据。原始分数、调用记录、标准答案、下载源码与日志不得放入 eval。评测输入与评分材料分开，Agent 只能访问被测源码和当次问题。
