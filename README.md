# metabolic_agent

管理员在「管理后台 → 模型与提示词 → 可选模型」点击「设为默认」，跟随默认的会话下次运行即使用该条目的配置。点击「恢复基础模型」可切回原模型服务。切换前可在条目的编辑面板测试连接。手动指定模型的会话保持原选择。

代谢工程研究助手。最初从 Windows 便携包导入，应用保存在 `metabolic-agent/`。当前生产基线同步包含远程知识 API、HTTP 浏览器兼容、部署模板与测试，范围见 [docs/PRODUCTION_BASELINE.md](docs/PRODUCTION_BASELINE.md)。前一次 Linux 基线交付记录保留在 [docs/RELEASE_BASELINE.md](docs/RELEASE_BASELINE.md)。

## Application

根据代码静态检查，应用包含 FastAPI 后端、DeepSeek Harness 智能体运行器、知识库文本与向量检索、结构化实验记录查询、证据引用、上传材料、用户工作区、账号与额度管理。

前端目前只有 `frontend/dist/` 构建文件，缺少可编辑源码与构建配置。本仓库包含后续单元/契约测试及 Linux HTTP 验收入口。历史真实 Kimi 与工具链验收见下列专题文档，本轮结果单独记录于发布基线说明；技术连通不等于科学结论准确率验收。

目录与模块说明见 [ARCHITECTURE.md](ARCHITECTURE.md)，导入范围及验证边界见 [docs/IMPORT.md](docs/IMPORT.md)。

外部 Neo4j 的固定版本只读接入见 [docs/NEO4J.md](docs/NEO4J.md)。它独立于包内样例库，提供实体查询、原始记录回读与版本化引用。

维护者更新到新发布的正式 Neo4j 版本，可执行 `bash scripts/update_neo4j.sh`；仅检查使用 `--check`。命令先验证、备份，再按需重新加载本应用，不触发图谱构建或发布。

## Version Control

默认分支为 `main`。每次提交保存一个可追溯的版本，提交说明应写清改动及其目的。

在项目根目录执行以下只读命令：

```bash
git status
git diff
git log --oneline
```

保存改动时，先检查内容，再按实际文件路径暂存和提交。例如，修改本文件后：

```bash
git diff -- README.md
git add -- README.md
git diff --cached
git commit -m "补充项目说明"
```

Agent 执行暂存、提交及其他 Git 状态变更时，遵循适用的 AGENTS.md 授权要求。

## Tracking Scope

`.gitignore` 默认排除密钥、本地环境、缓存、日志，以及根目录下的 `data/`、`outputs/`、`work/`、`trash/`。导入包的原始 ZIP、`runtime/python/`、`data/` 和 `config.env` 也不纳入版本控制。这些内容需要另行保存。

便携版配置模板为 `metabolic-agent/config.env.example`，密钥字段留空。忽略规则不能识别所有秘密，提交前仍需检查暂存内容。后续需要追踪小型测试数据或结果摘要时，应明确调整忽略规则。

## Development

本轮 Python 开发与测试使用 `opensyn`。已有临时服务继续使用其既有 `metabolic_agent_server` 环境，本轮不安装或升级该环境。Linux 测试使用相同 Python 3.11 的 `opensyn` 解释器，并只读复用已安装服务依赖；不是全新机器依赖安装验收。

原便携版的启动说明见 `metabolic-agent/README.txt`。该说明针对完整 Windows 分发包。仅克隆此代码仓库不会带上 Windows 运行环境、数据库或知识库，不能据此直接双击运行。完整 Windows 包仍保留在本地原始 ZIP 中。

Linux 启动脚本通过 `METABOLIC_CONDA_PREFIX` 选择环境；现有默认路径保留兼容性，使用 `opensyn` 时显式指定其路径。依赖、后台启动、停止及验证入口见 [docs/SERVER.md](docs/SERVER.md)。运行配置和数据独立于 Git 保存。

当前本机已接入真实 Kimi Coding Plan，默认模型为 `kimi-for-coding`，模拟模式关闭。密钥保存、模型配置、套餐用量与真实验收说明见 [docs/KIMI.md](docs/KIMI.md)。

“文本加图谱”当前使用非向量取证：Kimi调用正式图谱、按标题发现论文，再阅读对应版本原文并综合回答。Embedding已停用，不需要向量服务Key。实际覆盖边界及CLADD流程借鉴见 [docs/NONVECTOR.md](docs/NONVECTOR.md)；前一轮向量接入记录保留在 [docs/SEMANTIC.md](docs/SEMANTIC.md)。

当前页面使用从正式 Neo4j 中挑选的 24 篇、66 条记录的精选样例库。选择标准、论文清单、验证和回退见 [docs/CURATED_DEMO.md](docs/CURATED_DEMO.md)。精选样例不代表全库质量，正式 Neo4j 切版不会自动替换它。

Windows 包内观察到的依赖版本记录于 [docs/windows-bundle-packages.txt](docs/windows-bundle-packages.txt)，该文件是原包清单。Linux 安装入口为 `requirements-server.txt`，功能验收须以实际运行结果为准。

## Release Identity And Model Addresses

Nginx 与 systemd 的参数化模板、只渲染工具及公开入口浏览器验收见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。模板不额外禁止自助注册；当前原应用新账号额度为 0，由管理员分配后使用站点模型。模板渲染不启用服务或改变线上策略。

`/api/health` 返回本次进程启动时固定的 `build.revision`、`build.dirty` 和 `build.source_sha256`。后续通过域名验收时，对照部署记录中的提交、源码摘要和 `mock=false`，再检查实际业务链路。Git 元数据不存在时可设置 `APP_BUILD_REVISION`；未提供则明确返回 `unknown`。健康接口不代表知识库或真实模型已就绪。

管理员配置网络目的地。成员可以使用自己的 API Key，但只能复用管理员已配置并启用的模型服务地址，包括站点默认地址。新的或原有的未批准地址会返回权限错误；合法内网模型也应先由管理员明确配置。公网部署仍需出站网络控制和任务隔离，当前 local 沙箱不能视为完整的多租户隔离保证。

## Remote Knowledge API

独立只读知识服务、远程 Agent 适配和验证入口见 [docs/KNOWLEDGE_API.md](docs/KNOWLEDGE_API.md)。新实现位于 app/knowledge，当前代码基于 9ae2fde，已完成跨机部署、业务迁移与真实模型链路验收；运行状态在被 Git 忽略的私有运维记录中维护。

全量知识浏览、索引构建和后续实体版更新见 [Full library](docs/FULL_LIBRARY.md)。原库保留原位，页面和 Agent 按同一个不可变发布包读取。
