# PyCode

PyCode 是一款可自行部署的 **Python 代码仓库分析工具**。你可以用自然语言了解陌生项目，沿代码图谱追踪函数调用，或在修改接口前查找可能受影响的模块。Web 工作台中的每次分析都关联到具体的 Git 提交，方便你根据文件路径和行号回到对应版本核对源码。

[部署 Web 工作台](#部署-web-工作台) · [第一次分析](#第一次分析) · [更新快照](#更新快照) · [评测与适用范围](#评测与适用范围) · [日常维护](#日常维护) · [本地命令行](#本地命令行)

## 主要功能

在左侧选择一个项目，即可进入该项目的工作空间。每个项目独立管理仓库、快照和分析记录。

| 你想了解什么 | 在哪里操作 | 可以获得什么 |
| --- | --- | --- |
| 第一次读这个项目，应该从哪里开始？ | **分析工作台** | 询问入口、模块职责和执行流程，结合引用的源码理解回答。 |
| 哪些地方调用了这个函数？ | **代码图谱** | 按符号或文件路径搜索，查看定义、导入和调用关系，以及调用位置和解析依据。 |
| 如果修改一个文件，哪些地方需要复查？ | **分析工作台** | 指定目标文件，分析潜在影响范围，查看代码证据和执行轨迹。 |
| 上次的结论对应哪个版本？ | **分析历史** | 搜索以往的问题，按分析类型筛选记录，查看原回答，或在选定的快照上再次提问。 |
| 远程分支更新后，如何查看新代码？ | **快照与索引** | 重新构建索引，核对提交和索引状态，在当前版本和历史快照间切换。 |

PyCode 通过 Python 语法树提取代码结构，结合关键词检索、图谱关系和可选的语义检索查找相关源码。解释单个文件时，可以指定文件作为分析目标。系统会根据问题和已有证据选择快速问答（Fast）或由智能体（Agent）分步查找，快速问答也可能在证据不足时升级为 Agent。

Web 工作台以只读方式分析公开的 HTTPS Git 仓库，默认支持 GitHub、GitLab 和 Gitee。构建索引时无需安装目标仓库的依赖，也不会运行其中的程序。要分析本机目录或尚未推送的修改，可使用[本地命令行](#本地命令行)。

## 部署 Web 工作台

推荐使用 Docker Compose 在本机运行。准备好 Git 和带有 Compose 插件的 Docker，确保 Docker 已启动。前端、后端、后台任务、PostgreSQL 和 Redis 都由 Compose 管理，无需在宿主机单独安装 Python、Node.js 或数据库。

### 1. 获取源码

```sh
git clone --branch v3.0 https://github.com/yesterre/PyCode.git
cd PyCode
```

如果已有当前版本的源码，直接进入项目根目录即可。下文的部署和维护命令都在 `compose.yaml` 所在目录执行。

### 2. 配置环境变量

首次部署时，从[配置模板](.env.example)创建 `.env`。已有配置可以跳过复制步骤。

**Windows PowerShell**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

**macOS / Linux**

```sh
test -f .env || cp .env.example .env
```

打开 `.env`，先设置数据库密码和登录签名密钥，再根据需要启用模型。

| 配置项 | 何时需要 | 如何填写 |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | 首次启动前 | 替换模板占位值，使用可安全放入 URL 的随机密码。 |
| `PYCODE_JWT_SECRET` | 首次启动前 | 使用至少 32 字节的独立随机密钥，用于签发登录令牌。 |
| `OPENAI_API_KEY` | 使用智能问答时 | 填写模型服务的 API 密钥。 |
| `OPENAI_MODEL` | 使用智能问答时 | 确认模板中的模型对你的账号可用，或改为服务商提供的模型名称。 |
| `OPENAI_BASE_URL` | 使用自定义服务地址时 | 填写兼容接口的基础地址。使用默认服务时留空。 |
| `OPENAI_API_TYPE` | 切换接口类型时 | 默认使用 `responses`。若服务仅支持 Chat Completions，设为 `chat`。 |

以下命令生成两个独立的随机值。将第一行填入 `POSTGRES_PASSWORD`，第二行填入 `PYCODE_JWT_SECRET`，并妥善保管 `.env`。

```sh
docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_hex(24)); print(secrets.token_urlsafe(48))"
```

**无需模型密钥也可以注册账号、构建基础索引和浏览代码图谱。** 语义检索默认关闭，可通过 `PYCODE_EMBEDDING_ENABLED` 和模板中的相关配置单独启用。

> **数据隐私**　使用智能问答时，问题和检索到的源码片段会发送给配置的模型服务。启用语义检索后，生成向量时也可能向相应服务发送代码或查询文本。请确认服务商的数据处理方式和计费规则。不要提交 `.env`，也不要将密钥写入 `VITE_*` 前端变量。

### 3. 启动并访问

```sh
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps -a
```

首次启动会构建镜像并自动初始化数据库。`migrate` 是一次性迁移任务，显示 `Exited (0)` 表示迁移成功。

| 入口 | 默认地址 | 用途 |
| --- | --- | --- |
| Web 工作台 | <http://127.0.0.1:8080> | 注册、登录并分析仓库 |
| 就绪检查 | <http://127.0.0.1:8000/ready> | 检查后端配置、数据库迁移和 Redis 连接 |
| API 文档 | <http://127.0.0.1:8000/docs> | 查看接口定义和请求参数 |

默认配置仅允许本机访问。如果端口已被占用，可在 `.env` 中修改 `PYCODE_WEB_PORT` 或 `PYCODE_API_PORT`，重新执行启动命令后使用新端口访问。

## 第一次分析

以 PyCode 自身为例，先了解 **Python 文件怎样被解析，以及谁调用了解析函数**。前两步无需模型密钥。

### 1. 创建项目并构建索引

打开[工作台](http://127.0.0.1:8080)，选择 **创建账号**，完成注册并登录。进入 **项目管理 → 创建项目**，填写以下内容。

| 字段 | 示例值 |
| --- | --- |
| 项目名称 | `PyCode` |
| 仓库地址 | `https://github.com/yesterre/PyCode.git` |
| 分支 | `v3.0` |

导入其他仓库时，分支留空即可使用仓库的默认分支。仓库地址中请勿包含账号或令牌。当前不支持导入含符号链接、Git 子模块或根目录下已提交的 `.pclens/` 的仓库。

进入项目空间，打开 **快照与索引**，点击 **构建索引**。等待状态变为 **索引就绪**，确认页面显示的提交版本。

### 2. 用代码图谱定位调用者

打开 **代码图谱**，选择 **符号或文件**，搜索 `parse_python_file`。选择节点查看定义位置，再选择相连的调用关系查看调用点。可以对照 [`pycode/parser.py`](pycode/parser.py) 中的函数定义和 [`pycode/engine.py`](pycode/engine.py) 中的 `PyCodeEngine.build_index`，确认索引构建过程如何使用解析结果。

图谱按需展示局部关系。若提示“结果已截断”，可改用 **精确文件路径** 搜索 `pycode/parser.py`，或按节点类型缩小范围。

### 3. 提问并核对证据

配置好模型后，进入 **分析工作台**，点击 **指定分析目标**，填入 `pycode/parser.py`，输入问题并点击 **开始分析**。

> `pycode/parser.py` 怎样读取并解析 Python 文件，函数定义存在哪里？

先阅读 **回答**，再打开 **代码证据**，根据可用的文件路径、符号和行号核对关键结论。**执行轨迹** 展示本次分析实际执行的步骤，便于了解系统查找了哪些信息。

还可以追问修改 `parse_python_file` 的返回结构可能影响哪些模块，并用图谱定位需要复查的调用点。

> 图谱来自静态分析。虚线表示调用目标尚未确认，动态分派或反射也可能导致遗漏。评估变更时，请用源码审查和实际测试验证影响范围。

## 更新快照

快照记录某次 Git 提交对应的代码和索引。远程分支有更新时，进入 **快照与索引 → 重新构建索引**。

- **分支有新提交**时，PyCode 会获取远程代码，成功构建后即可使用新快照。本机尚未推送的修改不会被纳入。
- **提交没有变化**且已有可用索引时，PyCode 会复用已有快照，重复点击不会产生相同版本的副本。
- **需要复查旧结论**时，在项目空间右上角切换快照。新问题和图谱查询使用选中的版本，已有回答仍保留原来的版本关联。

要比较同一个问题在两个版本上的答案，先选中目标快照，再到 **分析历史** 打开原记录，点击 **再次提问** 并提交。

## 评测与适用范围

测评覆盖固定版本建库、检索、并发与故障恢复，以及真实模型问答。完整环境、输入、指标和复现方式见[评测索引](eval/README.md)。

| 评测 | 实测结果 |
| --- | --- |
| [B01 基础索引](eval/results/B01/20261223-offline-05/README.md) | Flask、pytest、SQLFluff、xarray 的固定版本共扫描 968 个 Python 文件，全部完成静态解析。 |
| [B02 语义检索](eval/results/B02/20261224-flask-4b-01/README.md) | Flask 的 8 道检索题中，加入真实向量后，进入最终上下文的必要证据覆盖率从 43.75% 提升到 56.25%。真实向量对照仅覆盖 Flask。 |
| [B03 接口与队列压测](eval/results/B03/20261224-b03-01/README.md) | 本机 Docker 环境使用模型替身。两个 Worker 执行槽的混合负载三轮确认档中位受理速率为 25.5 个任务/分钟，258 条 SSE 订阅均收齐持久化事件。 |
| [B04 并发一致性与恢复](eval/results/B04/20261224-b04-01/README.md) | 配额、幂等、版本与归属各测试 100 轮，35 轮故障测试均在观察窗内进入预期终态。冻结 Worker 后集中释放同项目任务的配额试验中，400 个已受理任务有 300 个因项目锁竞争失败。 |
| [B05 真实问答](eval/results/B05/20261225-b05-hy4-02/README.md) | 使用 `hy4` 的 `no_think` 档位并关闭 Embedding。6 道明确文件目标题中，两种策略都答全了必要事实，Fast 的耗时中位数为 24.3 秒，Always Agent 为 55.7 秒。24 道四库原题都直接走 Agent，48 个任务中有 24 个通过源码评分。两道证据不足题均触发升级，最终均未得到合格答案。 |

## 日常维护

| 操作 | 命令 |
| --- | --- |
| 停止服务并保留数据 | `docker compose stop` |
| 再次启动服务 | `docker compose up -d --wait` |
| PostgreSQL 和 Redis 已运行时应用新的问答模型配置 | `docker compose up -d --no-deps --force-recreate --wait backend worker` |
| 更新源码后重新构建 | `docker compose up --build -d --wait` |
| 查看所有服务状态 | `docker compose ps -a` |
| 查看最近的迁移、接口和任务日志 | `docker compose logs --tail=100 migrate backend worker beat` |

项目数据、分析记录和快照保存在 Docker 数据卷中。**`docker compose down -v` 会删除数据卷**，日常停机请使用 `docker compose stop`。升级前请按[升级与回滚指南](backend/DEPLOYMENT.md#升级与回滚)备份数据。

### 常见问题

- **工作台可以打开，为什么索引失败？** 查看 `worker` 日志，确认容器能访问远程仓库，仓库域名在 `PYCODE_GIT_ALLOWED_HOSTS` 允许的范围内，且指定分支存在。
- **启动时后端显示 `unhealthy`？** 先用 `docker compose ps -a` 和 `docker compose logs --tail=100 backend` 查看当前状态。后端冷启动或容器重建后可能超过健康探针时限。若后端随后显示 `healthy` 且 `/ready` 返回 200，可直接打开工作台。
- **就绪检查通过，为什么问答失败？** `/ready` 检查服务依赖。问答还依赖配置的模型服务，并以任务的实际结果为准。请核对模型名称、密钥、接口类型和服务地址，再查看 `worker` 日志。修改模型配置后按上表重建 `backend` 和 `worker`。
- **修改数据库密码后，为什么无法连接？** `POSTGRES_PASSWORD` 用于首次初始化数据库。仅修改 `.env` 不会更新已有数据库中的密码，请确认两处密码一致。

## 本地命令行

如果只需分析本机目录，可以使用 Python 3.11 或更高版本直接运行命令行工具。以下示例在 PyCode 根目录的 Python 虚拟环境中执行，无需启动 Web 服务或配置模型密钥。

```sh
python -m pip install -e .
pycode index ./pycode
pycode graph ./pycode
pycode query definitions ./pycode func:parser.py:parse_python_file
```

前两条 `pycode` 命令在目标目录的 `.pclens/` 下生成 `index.json` 和 `code_graph.json`。最后一条使用完整的函数标识查询定义，应返回一条结果。这里以 `./pycode` 为分析根目录，因此函数所在文件的相对路径是 `parser.py`。

分析其他项目时，替换目标目录和函数标识即可。运行 `pycode --help` 查看全部命令。

## 更多文档

- [部署、健康检查与升级回滚](backend/DEPLOYMENT.md)涵盖独立运行后端、数据备份、服务诊断和版本回滚。
- [前端开发指南](frontend/README.md)介绍本地开发服务器、API 代理和前端验证命令。
- [Compose 服务配置](compose.yaml)和[环境变量模板](.env.example)列出了各服务的端口、持久化目录和可调整参数。
