# Linux Server

## Environment

既有临时服务运行于 `metabolic_agent_server`，本轮同步不修改该环境。本轮开发与测试按当前用户要求使用 `opensyn`，只读复用现有已安装依赖，未安装或升级共享环境。直接依赖入口为根目录 `requirements-server.txt`，原服务环境的解析版本固定在 `requirements-server.lock.txt`。Python 版本为 3.11。锁文件不等于已经完成新服务器安装验收。

在项目根目录执行命令。启动脚本默认在项目父目录的 `conda_envs/metabolic_agent_server` 寻找环境，也可通过 `METABOLIC_CONDA_PREFIX` 指定已有环境的绝对路径。

新机器上的安装步骤如下。环境创建和依赖安装需先满足适用的授权规则。

```bash
# 先准备 Python 3.11 的 opensyn 环境；已有环境时核对依赖，避免无意升级共享项目。
export METABOLIC_CONDA_PREFIX="$(conda run -n opensyn python -c 'import sys; print(sys.prefix)')"
conda run --no-capture-output -n opensyn python -m pip install -r requirements-server.lock.txt
conda run --no-capture-output -n opensyn python scripts/serve.py --prepare
```

`--prepare` 只创建权限为 `0600` 的 `configs/server.env`，不启动数据库，也不会覆盖已有配置。配置已存在时直接使用或编辑该文件。

## Local Data

知识库包需单独准备。默认位置为 `metabolic-agent/data/kb/data-examples-handoff-20261113/knowledge_sample/`。本地恢复只能使用原包的知识库文件，不将 Windows PostgreSQL 数据目录作为 Linux 数据库直接使用。

没有配置 `DATABASE_URL` 时，应用通过 `pgserver` 在 `DATA_DIR/pg/` 创建独立 PostgreSQL。应用依赖 `vector` 扩展，能否成功加载必须通过实际启动检查。已有数据库须明确指定专属连接，不能把其他项目数据库作为默认目标。

初次启动生成管理员 `admin`。初始随机密码保存在 `DATA_DIR/server/admin-credentials.json`，该文件仅所有者可读。日志不打印密码，重启不重置既有账号。登录后可在网页中改密码；改密后该文件不再代表当前密码。

## Lifecycle

```bash
bash scripts/server.sh start
bash scripts/server.sh status
curl --fail http://127.0.0.1:8000/api/health
bash scripts/server.sh stop
```

后台进程由 tmux 会话 `metabolic-agent-server` 承载，关闭聊天或终端不会停止服务。`status` 只检查会话是否存在，真正就绪以健康接口为准。`stop` 发送 Ctrl+C，让服务正常退出；不操作其他会话。该方式不包含开机自启。

默认仅监听 `127.0.0.1:8000`。外部电脑可以通过 SSH 端口转发访问，再在浏览器打开 `http://127.0.0.1:8000`。需要直接开放网络访问时，应单独确定监听地址、认证和网络范围。

完整日志为 `outputs/server/server.log`，按 5 MB 轮转，保留 3 个历史文件。配置、数据、凭据、日志均由 `.gitignore` 排除。

## Concurrency

全站 Agent 同时运行上限默认为 **6**。代码默认值、Linux 部署模板和便携版配置模板使用同一数值。超过全站名额的运行排队，释放名额后继续。

每账号并发是独立设置。Linux 模板为每账号 1 个；未配置该项时，代码默认值为 3 个。调整全站上限不自动改变每账号额度、每日 token、工具次数或运行时长。

生效顺序是后台保存的 `limits.concurrent_runs` 优先于环境变量 `MAX_CONCURRENT_RUNS`，最后使用代码默认值。后台值为 0 或未设置时继承环境配置。更新旧部署时，需要同时核对实际私有环境文件和数据库中的后台覆盖值；修改模板不会自动迁移它们。后台更新应保留 `limits` 的其他字段。

后台修改几秒内对新运行生效。实际环境文件变化须在无活跃任务时正常重启本应用，并检查后台 API 和页面均显示 6。可在项目根目录运行以下隔离回归，无需模型请求或生产数据库：

```bash
conda run -n opensyn python -m unittest discover -s tests -p test_concurrency_limits.py -v
```

## Validation

新生成的模板默认 `LLM_MOCK=true`，不调用真实模型服务；当前本机部署已切到真实 Kimi，详情见 [KIMI.md](KIMI.md)。以下脚本只适用于显式开启模拟模式的服务，遇到真实模式会在发起问答前停止：

```bash
conda run --no-capture-output -n opensyn python scripts/run_unit_tests.py
conda run --no-capture-output -n opensyn python tests/server_smoke.py --config configs/server.env
```

脚本检查页面资源、匿名访问限制、管理员登录、知识库计数、文本检索、材料上传下载，以及经原始 Harness 执行的模拟问答与任务模式。测试会保留有 `[smoke]` 标记的会话和少量测试材料，不删除数据。

模拟测试通过只说明应用链路可运行，不能证明真实模型回答质量、向量查询或自动文件生成可用。真实测试需要提供有效模型配置、关闭 `LLM_MOCK` 并确认调用预算。不要将密钥粘贴到仓库、日志或提交内容中。

本轮复测结果和独立环境限制见 [RELEASE_BASELINE.md](RELEASE_BASELINE.md)。`run_unit_tests.py` 在应用导入前设置独立 `DATA_DIR`、不可连接的测试数据库 URL，并清除继承的模型密钥，不加载私有服务配置。直接运行 unittest 时必须自行建立同等隔离。HTTP smoke 会写入明确标记的测试记录，应只对独立验收服务执行。

## Migration Inventory

除 Git 代码外，迁移必须分别准备：PostgreSQL 逻辑备份与恢复、上传文件和工作区、基础知识库包、当前精选 schema、私有模型配置、Neo4j 只读查询服务及记录 CLI、固定发布指针与 manifest、corpus profile 及其原文资源。profile 中的绝对路径与本机地址需要在目标服务器重建，不能直接照搬。

当前语义向量通道停用，不必为恢复现有非向量流程迁移 GPU 编码环境；历史语义引用快照需要随数据库保留。公网开放前另行完成服务托管、HTTPS、Cookie 配置、网络访问策略和任务隔离验证。
