# B01 · 首次离线核验

**2026-12-23　｜　部分完成　｜　PyCode 7341abe　｜　真实模型调用 0**

本次从 PyCode 本地 Git 提交导出代码，在独立工作区运行。未运行业务服务，未访问业务数据库，未向模型提供商发送请求。本页只记录评测准备与离线功能检查，尚无检索质量、吞吐量、真实模型成本或任务成功率结论。

[环境清单](manifest.json) · [离线核验结果](summary.json) · [外部源码树核对](source-trees.json) · [阶段入口](../../../README.md)

## 实测记录

| 检查项 | 结果 | 边界 |
|---|---|---|
| SWE-QA 原始文件 | 4/4 Git blob 匹配，192/192 问答字段非空 | 参考答案语义仍需源码复核 |
| 抽样重算 | 8 开发、32 检索、48 问答、104 备用，行号与清单完全一致 | 留出题未运行问答 |
| 防止标签泄漏 | 88 个独立执行输入与 88 条评分材料配对，输入按字段白名单输出 | 后续运行时还须限制工具访问范围 |
| 重复检查 | 规范化后 192 个不同问题，非备用跨组文本相似度 ≥0.85 的候选为 0 | 只比较字符序列，不能排除语义近重复 |
| 外部源码目录 | Flask 83、pytest 260、SQLFluff 392、xarray 233 个 Python 文件，固定树均无符号链接或子模块 | Git 树元数据核验，未检出、未建库 |
| 既有定向测试 | 66 通过，0 失败 | 覆盖 Hybrid、Vector 与 Fast 证据预检，不代表全系统验收 |
| 开发题初始路由 | 8/8 命中 default_agent，0/8 走 Fast | 无目标参数，未调用生成模型，不能外推至正式题或实际用户 |

## 四个合成检索场景

使用两个临时 Python 文件建基础索引与图谱，用固定候选替代向量服务。通过正式 retrieve 与 build_code_qa_prompt 检查候选、Fast 提示词和诊断。测试夹具首次传入不规范的 UUID 导致运行失败，修正夹具后复跑成功。生产代码未改。

| 场景 | 调用模拟通道 | 向量候选进入 Fast 提示词 | 实际状态 |
|---|---|---|---|
| 普通查询 | 是 | 是 | ok |
| 精确符号 | 否 | 否 | ok |
| 指定文件的影响分析 | 否 | 否 | ok |
| 模拟提供商失败 | 是 | 否 | degraded，保留源码证据并发出 vector_provider_failed |

以上四项验证的是调用控制和渲染逻辑。真实向量相似度、生产 Worker 中的配置、Agent 最终上下文与语义索引状态仍未验证。

## 复现步骤

在清单指定的 PyCode 提交上放入 eval 与 tests/benchmarks/.gitignore，使用带项目测试依赖的 Python 3.12 环境。先按 [抽样清单](../../../protocol/PyCode_SWE-QA_抽样清单_v1.json) 取得上游原始 JSONL 字节，保留 LF。以下 PowerShell 示例需要联网获取公开题库。已有文件时可直接执行最后两条命令，使用未占用的运行编号。

```powershell
$source = "tests/benchmarks/B01/sweqa-source"
git -c core.autocrlf=false clone --no-checkout https://github.com/peng-weihan/SWE-QA-Bench.git $source
git -C $source -c core.autocrlf=false checkout c13deac7a0d99b0ca2e593e004c4739475785b08 -- Benchmark/flask.jsonl Benchmark/pytest.jsonl Benchmark/sqlfluff.jsonl Benchmark/xarray.jsonl
python -X utf8 eval/tools/b01_offline.py --dataset $source --run offline-replay-01
python -m pytest -p no:cacheprovider -q tests/test_a02b_hybrid_retrieval.py tests/test_a02b_vector_retrieval.py tests/test_a04_preflight.py
```

脚本拒绝覆盖已有运行目录。原始分组输入和评分材料落在 tests/benchmarks/B01 下。只能向执行进程提供对应组的题目和目标源码，不得把评分文件交给 Agent。独立复核源码树可在各个指定仓库使用 git ls-tree -r 对应提交，按文件后缀和模式 120000、160000 统计。

## 剩余工作与预算

- 本轮环境不能使用 Docker API 或直接下载目标项目压缩包，后续需在可访问 Docker 的本机项目会话完成四库检出、源码兼容性、静态建库及人工标注。真实服务验证前核对索引指纹和 Worker 实际配置。
- 本轮检索开发检查固定为 8 题，全部初始走 Agent。另加两道独立 Fast 冒烟题，避免用留出集调参。不要依据本轮的路由比例修改抽样清单。
- 现有 A01b 服务冒烟脚本使用 3 段固定输入，需显式开启 live，当前未调用。真实 B01 小库建向量的预计批次为各库向量输入分段数分别除以批量大小后向上取整并求和，另加独立查询、验证和重试。配置批量为 64，输入分段总数待建库，不能按文件数换算费用。未给预算前保持离线。
- A02、A07 与 Q-T03 的历史模拟向量或工程验证只用于回归。F-T05 用于已有调用点标注。B14 使用单线程索引消费者，正式负载需单独运行真实 Worker。B02 至 B05 仍未执行。
