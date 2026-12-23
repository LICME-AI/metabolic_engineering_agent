# Knowledge API

后续的版本解耦与受控发布见[KNOWLEDGE_RELEASES.md](KNOWLEDGE_RELEASES.md)。旧prepare_knowledge.py用于首次生成独立凭据；已有服务切数据版应使用knowledge_release.py，避免旋转现有token。

## Scope

本接口把正式 Neo4j 查询、原记录回读、正式语料的论文发现与原文阅读、精选展示查询封装为独立只读服务。知识主机保存知识资源，业务主机保存账号、会话、上传文件和引用。既有 Agent 的 MCP 工具名称与引用登记位置保留，不需要另建一个聊天 Agent。

当前实现 19 个操作。论文发现仍只按标题或标识符查询；正文关键词读取仍限定单篇。接口封装不扩大检索覆盖范围，也不构成科学准确性验收。向量工具继续关闭。

## Service

用项目既有独立环境运行，不安装新依赖。服务入口不导入 app.main，不初始化表、不导入知识包、不创建管理员、不启动聊天运行器。PostgreSQL 必须已经运行，并通过显式配置提供默认只读事务；启动时实查 default_transaction_read_only=on。精选查询还沿用原逐事务只读限制。

先创建私有配置的父目录。以下位置都由命令参数传入，输出路径必须不存在。

```bash
python scripts/prepare_knowledge.py \
  --source-config "$CURRENT_AGENT_CONFIG" \
  --service-output "$KNOWLEDGE_SERVICE_CONFIG" \
  --client-output "$KNOWLEDGE_CLIENT_CONFIG" \
  --data-dir "$KNOWLEDGE_STATE_DIR" \
  --client-url http://127.0.0.1:18764

python scripts/knowledge_api.py \
  --config "$KNOWLEDGE_SERVICE_CONFIG" --port 18764
```

生成器只复制知识查询所需设置，另生成独立 token，不复制模型或聊天认证密钥。两个配置文件均为 0600。服务只允许绑定回环地址。跨机访问经 SSH 隧道，或由操作者配置 HTTPS 入口。

## Protocol

`GET /health` 只返回进程存活信息，不能证明底层知识可用。`GET /v1/capabilities` 与 `POST /v1/query` 要求 `Authorization: Bearer <service-token>`。capabilities 返回操作名、各操作的参数 schema 与实际固定版本。

query 必填 operation、arguments、pins，可选 kb_schema。pins 包含 entity_release、quality_release、corpus_version、profile_fingerprint、demo_schema。客户端须显式配置这些值，不自动接受服务端的新版本。只有配置的展示 schema 与 public 旧引用可查询。未知操作、未知参数及无界 limit 不接受，不提供 SQL、Cypher、脚本或任意文件读取入口。

图谱操作为 graph.status、graph.search、graph.record；语料操作为 corpus.status、corpus.find、corpus.read。精选展示操作对应 kb.overview、kb.facets、kb.search_chunks、kb.list_records、kb.get_record、kb.list_papers、kb.get_paper、kb.read_source、kb.get_evidence、kb.find_entities、kb.get_entity、kb.find_records_by_entity、kb.heatmap。

响应包含 api_version、operation、pins、requested_schema、data、sha256。sha256 用于核对传输内容与保存快照；对端身份由 HTTPS 或核验主机公钥的 SSH 提供。客户端拒绝重定向和环境代理，不进行失败重试或本地数据回退。服务并发查询上限为 2，请求体上限 16 KiB，默认响应上限 1 MiB。客户端默认总超时 40 秒，服务读取请求体上限为 10 秒。底层图谱读取与 SQL 查询保留各自的时间和输出预算。

## Agent Integration

将生成的客户端配置作为私有 overlay 合入业务主机的 server.env。须保留原业务 DATABASE_URL、DATA_DIR、SECRET_KEY、模型配置和运行参数。不要用该 overlay 整体替换 server.env。KNOWLEDGE_API_URL 非空时，精选展示的统一只读装饰器、正式图谱工具与原文服务都转向远端。业务主机无需 NEO4J_ENDPOINT、NEO4J_POINTER_PATH、NEO4J_QUERY_PYTHON、NEO4J_QUERY_SCRIPT 或 CORPUS_PROFILE。

远程模式跳过本地知识包导入和向量初始化；业务表仍由原应用维护。新增服务 token 从 Agent 子进程环境过滤，真实查询在后端执行。正式图谱和原文继续保存原版本化引用快照；新增精选引用保存原文或记录快照及版本组。已保存快照可以在 API 离线时回放。旧精选引用缺少完整快照时，离线仍返回已保存 quote，并标记原文服务不可用，不编造缺失上下文。

当前前端只有构建文件，未增加页面交互。历史引用的 unavailable 标记是否呈现给用户尚需正式服务器浏览器验收。

## Tunnel

223 主动连接 82，并请求 `-R 127.0.0.1:18764:127.0.0.1:18764`。82 的转发入口只面向本机。专用账号不提供 shell，公钥通过 restrict、port-forwarding、permitlisten 和 permitopen 限定 TCP 访问。使用用户在可信渠道提供的 82 主机公钥固定 known_hosts，不自动信任扫描结果。[OpenSSH key restrictions](https://man.openbsd.org/sshd.8)

scripts/knowledge_tunnel.py 接受 0600 JSON 配置，字段为 host、user、ssh_port、remote_port、local_port、identity、known_hosts。私钥和 known_hosts 必须是绝对路径、非链接的私有常规文件。`--check` 仅输出命令。实际连接启用严格主机核验、失败退出和 SSH 保活；长期重连由服务管理器负责。[SSH client configuration](https://man.openbsd.org/ssh_config.5)

先验证临时隧道与真实查询，再启用 systemd 后台服务。系统服务或用户服务的路径、用户与端口应由实际私有配置确定。当前部署已经启用用户级 systemd 服务，并验证了进程异常恢复。实际运行位置和服务名见私有运维记录；主机重启尚未验收。

## Validation

```bash
python scripts/run_unit_tests.py --output "$NEW_UNIT_RECEIPT"
python scripts/verify_knowledge_api.py \
  --service-config "$KNOWLEDGE_SERVICE_CONFIG" \
  --client-config "$KNOWLEDGE_CLIENT_CONFIG" \
  --output "$NEW_LIVE_RECEIPT" --port 18764
```

live 脚本启动独立临时服务，验证全部操作、匿名拒绝、无本地资源的适配、断线后的引用回放和指针前后一致，最终停止该服务。输出路径必须是新文件。它不调用付费模型，也不证明 82 跨机连通、开机恢复、真实 Agent 科研回答质量或业务迁移成功。

## Deployment Order And Recovery

顺序为：核验 82 主机公钥，创建受限隧道账号，启动 223 独立 API 与临时隧道，从 82 验证实际查询，安装已验证代码并合入客户端私有配置，再迁移业务数据，最后验收 Agent 和持久运行。知识图谱与语料不打包迁移。业务迁移须排除知识表，并逐项核对账号、会话、上传文件与历史引用，不直接恢复先前的全库备份。

首次候选验证保留原运行目录；后续正式部署已经应用远程适配。部署时先备份目标文件和私有配置，确认无活跃运行后切换。需要恢复时停止本次新增服务，回用备份代码与配置。保留全部备份、测试数据与密钥文件，不自动清理。
