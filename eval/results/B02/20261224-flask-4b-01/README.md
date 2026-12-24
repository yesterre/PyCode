# B02-3 Flask 单库检索消融

运行编号 `20261224-flask-4b-01`。Flask 的 A–E 组各完成 8/8。本轮沿用 B02 原定的同一源码提交、分块、8 道检索留出题和 21 个必要证据单元。证据标注由 Codex 事先核查，尚无独立人工复核。[指标数据](summary.json) · [运行清单](manifest.json) · [四库 A/C 基线](../20261224-retrieval-01/README.md)

## 检索结果

| 组别 | Recall@6 | 最终证据覆盖 | Hit@6 | MRR@6 |
|---|---:|---:|---:|---:|
| A 关键词 | 43.75% | 43.75% | 62.50% | 0.3125 |
| B 真实向量 | 68.75% | 51.04% | 75.00% | 0.5875 |
| C 关键词＋图谱 | 43.75% | 43.75% | 62.50% | 0.3125 |
| D 关键词＋真实向量 | 56.25% | 56.25% | 75.00% | 0.5208 |
| E 关键词＋真实向量＋图谱 | 56.25% | 56.25% | 75.00% | 0.5208 |

- B 相对 A 的 Recall@6 增加 **25.00 个百分点**，逐题 5 胜、1 平、2 负。B 组有 3 道题在从候选到实际渲染的过程中丢失必要证据。D 组的实际覆盖最高，与 E 组持平，比 A 组高 **12.50 个百分点**，逐题 1 胜、7 平。C 对 A、E 对 D 的 Recall@6 均为 8 平。
- 生产回放中，6/8 题因精确符号跳过向量，另 2/8 题请求并选中向量证据。端到端 Web 路径和生成答案未纳入本轮。8 道单仓题仅用于观察 Flask 上的增益。

## 实际用量

索引确认有 **3,109 个 2,560 维向量**，绑定 Flask 提交 `85c5d93cbd049c4bd0679c36fd1ddcae8c37b642`。共发起 57 次请求，全部成功且有用量记录。49 批文档向量用了 **143,259 Token**，8 次题目查询用了 **234 Token**，合计 **143,493 输入 Token**。没有失败、重试或生成模型请求。按此前核对的目录单价 0.6 元／百万输入 Token 换算，约 **0.086 元**，以实际账单为准。[腾讯云 TokenHub 模型价格](https://cloud.tencent.com/document/product/1823/130055)

## 运行口径

新模型为 `kinfra-text-embedding-4b`。计划 49 个文档批次和 8 次查询，首个文档批次用于验收接口、返回维度及用量。B、D、E 和生产 Retriever 回放在本地共用已缓存的查询向量，适配器及 SDK 均关闭自动重试。原始分块、向量、逐批用量、试题、标注和逐题收据留在 Git 忽略的测试目录。

五组沿用生产加权 RRF 和 Evidence Pack，统一最终 K=6。Recall@6 逐题计算前六个去重片段覆盖的必要证据比例，再按题平均。最终覆盖按实际渲染出的源码复算。生产回放保留精确匹配与结构化分支，向量消融组按实验配置强制使用各自的候选来源。

## 复现

复用已冻结的 B02 标签和经过核验的 Flask 基础索引。切换到新的运行编号时，以下第二条命令会发起最多 57 次 Embedding 请求。已完成的运行可直接执行最后一条重算，不需要 API。

```powershell
$py = '.venv/Scripts/python.exe'
$run = 'b02-flask-replay-01'
& $py -B -X utf8 eval/tools/b02_retrieval.py --run $run --flask-subset-of 20261224-retrieval-01 freeze
& $py -B -X utf8 eval/tools/b02_live.py --run $run --live --max-requests 57 --repos flask --flask-model kinfra-text-embedding-4b
& $py -B -X utf8 eval/tools/b02_retrieval.py --run $run live-cache
& $py -B -X utf8 eval/tools/b02_retrieval_summary.py --run $run
```
