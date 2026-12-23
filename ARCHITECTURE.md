# Architecture

## 科学术语检索

网页 `library.browse` 和工具 `kb.search_chunks`、`kb.list_records` 共用全量知识读取服务的查询计划。
`query_plan.py` 负责分词与 FTS 参数构造，`notation.py` 在原文和原始字段上验证记号与量值。
`grounding.py` 按固定发布版本查询实体、别名及角色，缓存键包含清单指纹。
`ranked.py` 使用该版本的记录行号合并实体命中和文本命中，先做筛选和去重，再统一计算文献、数量和当前页。
`passages.py` 回读原文、区分参考文献并按论文和区间去重。缩写的解释只来自当前论文。
`retrieval.py` 将两路结果及各自的状态一并传给页面和工具。

原始提取、归一化决定和既有只读索引都不需要迁移。上线时按既有知识发布机制生成带新读取代码指纹的版本，核对数据指纹一致，保留旧版本服务供已固定的会话继续使用。
工具注册文件 `agent/tools.py` 已超过 500 行，本次保留既有工具注册与引用调用位置，避免改变工具签名及快照契约。检索实现放在上述独立模块。

详见 [检索行为与验收](docs/scientific-search.md)。

## 站点默认模型

`PUT /api/admin/default-model` 仅接受管理员请求。`model_id` 指向已启用的站点模型，显式传 `null` 恢复基础模型。`settings.site_default_model_id` 只存标识，未设置或引用失效时沿用 `model.default`。选择与停用、删除锁定同一行，活动默认项须先切换再停用或删除。运行和用量表的模型名均限制为 64 字符，选择或修改默认项时验证这个上限。

`GET /api/models` 中 `default.id` 仍为空，`default.source_id` 和 `source_label` 描述所选条目。空会话选择在运行时与手动选择复用同一解析路径，按需继承基础服务的地址、协议、密钥与输出上限。核验及独立看图配置保持不变。保留既有 `agent/manager.py` 的排队和执行入口，选择、恢复和保护逻辑独立在 `app/site_default.py`。前端从 `frontend/library/SiteDefault.js` 经 `python scripts/build_library_frontend.py` 构建。

## Knowledge Publication

`knowledge/releases/`分离不可变公开Bundle、私有worker配置、注册状态机、只读gateway与请求/问答版本上下文。`scripts/knowledge_release.py`是本地发布入口，`scripts/release_tools/`负责冻结小型运行工件和真实预检；每版worker使用独立进程，避免全局配置或语料缓存串版。科学基线变化不属于轻量实体发布。消费者默认保留pinned模式，协议、约束和启用顺序见[KNOWLEDGE_RELEASES.md](docs/KNOWLEDGE_RELEASES.md)。

## Full Library

`backend/app/library/`分离磁盘查询、记录投影、身份关联、来源阅读和证据核验；运行时不导入业务数据库。contentless FTS只保存词项与位置，完整科学字段和原文从原位核验读取。构建入口为`scripts/build_library*.py`，实体词项由`release_tools/library_terms.py`从同版身份决定生成；发布校验拒绝混版。分页API位于`routers/library.py`，页面和Agent共用相同Bundle和Worker。

`frontend/library/`是可编辑的React全量页面，复用既有React/路由运行时；`build_library_frontend.py`生成有哈希的静态资源图，原页面保留为旧发布及高级视图的兼容入口。没有引入npm构建依赖。数据契约、重建与切版流程见[FULL_LIBRARY.md](docs/FULL_LIBRARY.md)。

`library/evidence.py`以兼容视图保留主张、原文引句和章节/表图描述，明确单对象、空值和格式异常；不修改原始JSON，不推断逐字段支持。`quote_location.py`将有界的字面/已知格式匹配映射回原文坐标，位置候选与引句匹配分开。`evidence_summary.py`校验小型汇总与不可变索引及知识版本的一致性；`build_library_evidence.py`离线生成汇总、复用大索引，运行时不全库扫描。Agent分页与原文引句工具在`agent/library_evidence.py`，冻结引用保留位置和匹配状态。重建与验收契约见[EVIDENCE.md](docs/EVIDENCE.md)。

## Deployment And Browser Compatibility

`frontend/compat/browser-compat.js`为原生UUID与剪贴板缺失提供兼容；`scripts/build_frontend_compat.py`精确修补两处既有复制事件并生成版本化JS引用图。它不尝试恢复原始前端工程，保留原有dist资源以便回退。

`deploy/`保存公开HTTP代理和用户服务模板；`scripts/render_deployment.py`只负责校验输入、渲染和拒绝覆盖，不包含远端连接、服务安装或配置应用。资源上限必须显式提供。浏览器验收脚本位于tests/browser_http_uuid.py与tests/browser_registration.py，属于可选开发验证，不导入服务器运行入口。

## Layout

应用位于 `metabolic-agent/`，保留导入包的相对路径，避免改变现有路径计算。

| Path | Responsibility |
| --- | --- |
| `backend/app/main.py` | FastAPI 入口、路由注册、启动生命周期和静态前端托管 |
| `backend/app/routers/` | 账号、对话、工作区、证据、对比、模型配置与管理 API |
| `backend/app/agent/manager.py` | 运行编排、并发限制、会话恢复、事件处理与结束清理 |
| `backend/app/agent/runner.py` | 通过 JSON 行协议与后端通信的 DeepSeek Harness 子进程 |
| `backend/app/agent/gateway.py` | 模型请求网关 |
| `backend/app/agent/mcp.py` | 按运行上下文提供 MCP 工具 |
| `backend/app/agent/tools.py` | 知识库、实验记录、证据夹、材料与记忆工具 |
| `backend/app/kb/` | 知识库导入、实体与记录查询、文本与向量检索 |
| `backend/app/db.py`, `models.py` | PostgreSQL、pgvector 与 SQLAlchemy 数据模型 |
| `frontend/dist/` | 已构建的网页静态文件 |
| `runtime/launcher.py`, `*.bat` | Windows 便携版启动入口 |

## Runtime Boundaries

本次交付以实际运行源快照为基线。新增 `agent/result_files.py` 统一结果导出的路径、链接、大小和文件类型边界；Linux 逐级使用目录描述符及 `O_NOFOLLOW` 打开文件。`agent/model_policy.py` 规范模型地址并限制成员只能复用管理员批准的站点目的地；路由与实际请求前均检查。`release.py` 只在启动时固定 revision 和源码摘要，健康接口复用该快照。

Linux 运行器使用独立 session/process group，强制取消时终止整组，包括组长已退出但后代尚存的情形。该验收针对 local 驱动；容器内进程的完整回收没有在本轮运行验证。

从代码可知，数据库初始化和知识库导入会在应用启动过程中发生。初次导入基线阶段未执行这些动作；Linux 服务通过独立配置和数据目录执行初始化，实际状态以运行报告为准。

原包中的 `data/`、`config.env` 和 `runtime/python/` 不提交。运行器依赖外部 `deepseek_harness` SDK；包内依赖版本清单仅作为溯源信息。

## Server Entry Points

`scripts/serve.py` 编排配置加载、管理员初始化和 Uvicorn 启动。`scripts/server_setup.py` 负责私有配置与初始账号，不改写应用业务逻辑。`scripts/server.sh` 管理独立 tmux 会话。`tests/server_smoke.py` 通过 HTTP 检查运行中的服务，不在测试进程导入应用或启动数据库。

运行配置为 `configs/server.env`，独立环境位置可通过 `METABOLIC_CONDA_PREFIX` 指定。默认仅本机监听，模拟模型开启；数据库和知识库保存在应用 `data/` 中，日志和测试报告保存在 `outputs/` 中。

## Published Graph Adapter

`backend/app/neo4j/client.py` 只负责有界 HTTP 查询和双版本检查；`neo4j/records.py` 负责已有只读 CLI 的固定参数、指针检查、超时和输出预算。`agent/neo4j_tools.py` 将结果接入原 MCP 注册、运行预算和引用快照。`routers/neo4j.py` 提供登录后的检查接口。

该适配不更改图谱、归一化进程或数据库 schema。运行配置为私有配置。引用详情返回已持久化载荷，不使用当前图谱覆盖历史引用。原样例工具继续保留，外部工具仅在 hybrid 模式且显式启用时可见。

维护者切版入口为 `scripts/update_neo4j.sh` 和轻量 Python 入口。`neo4j/publication.py` 发现并核验正式双版本及实际读取；`operator_config.py` 管理互斥、私有备份与原子配置替换；`operator_runtime.py` 只控制本项目会话并核对加载的版本；`operator_update.py` 编排切换与失败恢复。配置字段保留与应用状态分开验证，不引入页面按钮、归一化写入口或定时更新。

## Large Modules

导入基线中的 `agent/manager.py` 为 816 行，`kb/importer.py` 为 509 行，`kb/service.py` 原为 598 行，本次样例路由后为 618 行。已评估拆分：保留原查询和编排结构以限制接入范围。manager 仅新增工具标题和选择提示，Neo4j 核心逻辑放在独立模块；importer 保留旧样例导入，service 仅增加统一读路由、按 schema 隔离缓存及必要字段投影。新样例构建、入库和数据集路由均放在独立模块，不继续堆进 service。

MCP工具与引用登记继续集中在`agent/tools.py`以保持既有工具名称和调用边界；本次仅修正同版引用、收藏快照和分页，完整数据查询、索引构建与前端精确变换均在独立模块，不将存储逻辑并入该入口。

后续可按运行生命周期与事件处理、导入解析与入库、文本检索与结构化查询拆分。本次未实施重构，也未将保留原状视为代码质量验收。

## Curated Display Dataset

`app/demo/profile.py` 盘点冻结候选，`screening.py` 定义非空字段与培养条件门槛，`build.py` 按显式记录清单校验原文并建立展示投影，`identities.py` 保留正式身份判定，`install.py` 在事务中建立独立且不可覆盖的 PostgreSQL schema。构建不改原始科学字段和 Neo4j；测量裁剪有索引映射，原记录完整保留。样例清单见 `configs/demo-selection.json`。

`kb/dataset.py` 用 ContextVar 和只读 Session 为知识库查询设置局部 search_path，不影响用户业务表或全局连接。缓存以 schema 隔离；不存在或缺少回执的展示 schema 明确失败。列表/检索只读当前展示集，显式旧 ID 详情可回读 public。旧引用默认为 public，新引用保存 schema 并使用版本化 ref_id，防止展示切换后混用来源。

私有 `DEMO_KB_SCHEMA` 指向固定展示集。正式 Neo4j 切版与精选样例重制分开执行。原 18 篇样例和所有用户表保留，重新启动时的旧 importer 只核对 public 既有版本。前端仅应用可重放的文案补丁，入口 `scripts/patch_demo_copy.py`，保留导入布局。复现、范围和回退说明见 `docs/CURATED_DEMO.md`。

## Real Kimi Provider

模型服务支持通用私有字段 `LLM_BASE_URL` 和 `LLM_API_KEY`，保留旧 DeepSeek 字段作为回退。`agent/endpoints.py` 单独管理 API 地址，接受含或不含 `/v1` 的 Base URL，避免重复路径。Kimi 使用原生 Anthropic 事件通道，因此工具调用、工具结果与思考内容直接透传；OpenAI 转换分支继续保留。

`scripts/set_llm_key.py` 通过隐藏输入和原子写入保存密钥；`scripts/configure_kimi.py` 备份配置及相关 settings，并配置 Kimi 站点模型、默认项和订阅计价。全局真实密钥只留在后端，sandbox 子进程过滤新增通用密钥和 Kimi/Moonshot 变量，运行器继续使用每次运行的内部网关令牌。连接测试在模拟模式明确失败，避免模拟联调被当成真实调用。

模型请求发生前检查密钥，错误响应遮蔽上游回显的完整密钥。模型列表的认证、权限和额度错误立即返回。请求使用本项目真实 User-Agent。当前默认 `kimi-for-coding`，全站人民币估算费率设为零，以 token 反映 API 用量；会员套餐余额不由本站推算。真实验证只证明服务/工具/综合输出链路，科研结论独立验收见 `docs/KIMI.md` 的边界说明。

## Published Semantic Retrieval

`app/semantic/contracts.py` 管理向量与指纹契约，`scope.py` 约束图谱/语料发布与相容回执，`evidence.py` 负责原文成员、哈希及字符切片，`graph.py` 只执行固定索引的有界只读查询。`encoder.py` 复用原本地Qwen协议，`process.py` 隔离JSON工作进程及资源，`service.py` 供Web/MCP调用。每个模块职责独立，均低于500行。

Web环境不加载CUDA依赖。编码器运行于独立环境，固定GPU、CPU线程、显存和串行并发；图查询运行于既有KG只读解释器。工作进程只继承允许环境变量，不继承LLM密钥。停止本应用会关闭工作进程。编码协议以已存文献重编码相容结果、编码器代码和依赖版本锁定。

新增 `neo4j_semantic_search` 和 `neo4j_read_passage`，共享原MCP预算和引用登记。来源快照仍使用neo4j引用类型，详情直接返回冻结文本，不访问当前图谱。独立鉴权API位于 `/api/neo4j/semantic/`。后台状态区分本地语义检索与旧云端样例向量服务；保留原布局，分发包文案补丁可由 scripts/patch_semantic_status.py 重放。

本轮重新评估827行的manager：只增加工具标题与路由背景，编码、索引和来源核验均在独立新模块，不进行无关重构。618行的本地kb/service保留当前样例路由。新图谱正式发布不会自动混入语义查询，指针或profile不匹配时明确拒绝；当前切版工具与semantic profile的协同刷新仍需下一步补齐。质量限制及运行说明见 `docs/SEMANTIC.md`。

## Non-vector Evidence Retrieval

当前部署按用户要求停用两类向量入口。`app/corpus/`独立管理固定发布范围、标题元数据目录、原文读取和配置服务，不导入编码库或使用Neo4j向量索引。`agent/corpus_tools.py`注册发现/读取工具和冻结引用，`routers/corpus.py`提供鉴权API。正文来自manifest指定源文件并做hash校验；历史新旧来源引用都从保存快照回放。

LLM的规划、图谱取证、原文核对与综合流程借鉴CLADD的职责设计，复用当前工具循环；不是原版多agent复现。论文发现覆盖43,178篇直接ID交集，只搜标题/标识符；正文关键词查询限定单篇，不冒充全库全文索引。服务单进程RLock串行保护小型LRU和配置加载，预算限制每篇32MiB、每次100行/6,000字符；不构建新数据库或全文索引。

再次评估超过500行的manager、kb/service与tools：本轮只添加路由提示、配置门和工具注册，核心来源逻辑分离到新模块，保留既有结构以免扩大改动。页面只同步“非向量”状态文案。配置、验收边界及未完成项见docs/NONVECTOR.md。

2026-12-08 再次评估现有大模块：此次不重写运行管理器、工具注册或查询服务，避免把运行版本同步扩大为架构重构。结果文件和模型目的地安全逻辑已拆入独立模块；管理器仅负责调用和存储，模型路由仅负责权限、请求与响应。前端保留部署产物，源码重建是后续独立工作。

## Remote Knowledge Boundary

app/knowledge/contracts.py 定义固定操作及参数、版本组与内容指纹；client.py 负责有界远程请求，backend.py 路由图谱和原文读取，service.py 复用现有只读查询，api.py 提供独立鉴权入口，snapshots.py 保存和回放远程精选引用。scripts/knowledge_api.py 不加载聊天应用 lifespan。服务不接受查询语言或调用者文件路径。

kb/dataset.py 在原读路由入口选择远程，不从业务数据库读取本地知识数据。原文 configured() 同样选择远程；正式图谱工具与路由复用 backend.py。已有引用登记仍由 Agent 本地业务数据库完成。agent/tools.py 本轮为 489 行，核心新增逻辑独立于该文件；未改变超过 500 行的 manager 或 kb/service，继续保留原已有职责边界评估。

知识服务和客户端配置分开生成，模型密钥不进入知识服务。服务数据库连接启动时验证默认只读事务；不创建数据库、表、账号或知识索引。通信失败和版本漂移拒绝查询，已保存引用从本地快照回放。远程模式缺少本地图谱路径不会触发 CLI 或语料文件访问。
## V7.8 核查版

身份图及展示目录用同一个核查文件摘要绑定。新建索引与封存分离，以免旧数据被赋予新身份。构建器位于 `scripts/release_tools/audited_catalog.py`、`audited_statistics.py` 和 `edition.py`。查询端由 `app/library/audited.py` 处理单次提及、关系、材料和表格意见。原有 `agent/tools.py` 继续保留各工具入口和证据登记，避免改变工具注册接口。版本专用 UI 组件在 `frontend/library/Audited.js`，发布物由既有构建脚本生成。详见 [接入契约](docs/AUDITED_LIBRARY.md)。
