# Full library and versioned normalization

页面与 Agent 通过同一个只读发布包读取全量知识。原始抽取物、身份决定和原文保留原位；账号、聊天与上传文件仍在应用业务数据库中。Git 只同步代码和公开契约，不同步数据库、私有清单、指针、配置或访问凭据。

## Data and query contract

当前固定科学基线包含 46,174 篇论文、816,767 条抽取记录，正式原文覆盖 43,178 篇。没有实体提及的记录仍在全量列表中。24 篇/66 条精选作为筛选条件保留。这些数目不代表身份全部解析成功，也不代表独立科学验收通过。

| Artifact | Stores | Reads from original location |
| --- | --- | --- |
| library.sqlite | 分页卡片、名称、筛选键、记录 SHA、源位置和论文元数据 | 完整科学字段按记录位置读取、核验原始 SHA |
| entity-index.sqlite | 身份名称和实体到记录的关联 | 完整身份决定保留在原决定库 |
| term-index.sqlite | 词项、身份与记录关联、输入版本 | 从该版决定库和提及库生成，拒绝跨版本复用 |
| source-index.sqlite | contentless FTS 词项、原文字符和行位置 | 原文按需读取，来源 SHA 校验 |
| record-search.sqlite | contentless FTS，全部报告字段及显示别名 | 完整字段不复制到 FTS 中 |

浏览器每次最多获取20条记录和20篇论文，接口分页上限50；原文每段最多6000字符。Worker 使用磁盘查询和有限缓存，不把全库 JSON、SQLite 或原文装入内存。有限查询超时会明确报错，不能当作零命中。首次启动校验全部索引 SHA，之后逐次检查工件状态和发布准入；禁止原位修改已发布工件。

记录搜索是词项 AND/prefix 匹配，支持有限常用中文别名，不是任意中文自动翻译、向量语义理解或穷举科学检索。原文返回最多5个候选，并与提取记录摘要区分；参考文献段不能证明被引实验发生在当前论文中。宿主、产物和精选条件按存在相应记录的论文约束原文候选，候选片段本身仍需核对实验上下文。

已收藏的内容通过`GET /api/evidence/{id}/snapshot`按所属账号读取，详情和报告均从保存的快照回放；知识服务离线时不自动换成当前版本。Agent筛选工具支持offset分页，不将“分布未汇总”解释为零。

`GET /api/library/browse` 支持 q、search_type=all|records|source、host、product、paper、featured、paper_offset、record_offset、limit。详情、原文和证据入口分别为 `/api/library/record/{id}`、`/api/library/source`、`/api/library/evidence/{id}`，均要求登录和固定版本。Agent 复用同一个 Worker 的受控操作，不获得任意 SQL、文件或图写入权限。复杂图关系仍使用已有 graph 工具。

## Build a later normalization version

前提是新身份版已经正式发布，与当前科学基线匹配，而且旧版原始资源仍完整保留。生成候选不会改变生产指针，也不会推进 Agent 的数据版本。以下变量全部由操作者从受控配置提供，目录必须是新目录；脚本不安装依赖、不移动原库。

```bash
python scripts/prepare_library_inputs.py \
  --source-config "$KNOWLEDGE_CONFIG" --pointer "$NEW_ACCEPTED_POINTER" \
  --output "$NEW_INPUTS" --featured-manifest "$OLD_CATALOG"
python scripts/build_library.py --config "$NEW_INPUTS/build.json" --build "$NEW_BUILD"
python scripts/build_library_entities.py --pointer "$NEW_INPUTS/pointer.json" --base "$NEW_BUILD"
python scripts/build_library_sources.py --manifest "$NEW_BUILD/full-manifest.json"
python scripts/build_library_record_search.py --manifest "$NEW_BUILD/complete-manifest.json"
python scripts/knowledge_release.py prepare \
  --source-config "$KNOWLEDGE_CONFIG" --pointer "$NEW_INPUTS/pointer.json" \
  --catalog "$NEW_BUILD/release-manifest.json" --root "$NEW_PREPARED_ROOT" \
  --port "$NEW_WORKER_PORT" --query-python "$GRAPH_PYTHON"
```

使用现有项目 Python 环境，后台串行运行，保留日志并核对时间、内存和磁盘预算。首次构建默认3小时/阶段、至少100GiB空闲空间；记录投影每1000条保存检查点，恢复时验证输入身份，完成后拒绝覆盖。其他索引失败后使用新目录，失败工件保留用于排查。

当前安全路径会重建派生索引；暂未实现跨版本复用原文 FTS 的自动优化。原文与科学基线不会重复搬运。归一化新版的变化可能影响显示名称、实体链接和命中结果，因此必须对原始 SHA、精选集合、无提及记录、样本身份、来源、引用和真实 Agent 行为重新验收。科学基线或原文版本改变属于另行迁移，不套用轻量身份切版。

## Publish, pin and roll back

发布入口拒绝中间清单：必须具备五类索引、同一输入版本的内嵌标识及记录字段/原文两类阳性读回。

按 [KNOWLEDGE_RELEASES.md](KNOWLEDGE_RELEASES.md) stage → 启动独立冻结 Worker → check → generation CAS activate；回退使用保留且重新验收通过的旧版。启用前保留旧 Worker。新旧代码与数据包分别标识，保持上一版19项只读操作兼容。

页面打开时获取一次 Bundle，并给后续读取和收藏传 `X-Knowledge-Release`；点击“刷新版本”才采用最新发布。就篇提问只预填草稿，首次实际发消息时传该版 ID。一轮 Agent 执行固定同版；已经持久化的引用和证据矩阵使用保存快照，不能用当前身份结果覆盖历史。

新版页面能识别旧精选发布并展示原有页面。跨版本已经收藏的同一记录保留原收藏快照；可在不同项目分别保存，不会静默改写旧收藏。

代码发布顺序：开发服务器隔离业务库和候选知识服务 → 软件、浏览器及真实 Agent 验收 → GitHub PR/CI/评审 → 明确合并 → 生产排空交接 → 冒烟与观察。不要启动第二个共享生产库的应用；启动恢复逻辑会中断已有任务。保持注册、账号、模型、额度和资源策略，排空检查同时覆盖 Run 和 CompareBatch。
## V7.8 核查版追加说明

带有独立提及和并列引用的版本按 [V7.8 建库说明](AUDITED_LIBRARY.md) 准备专用索引和摘要。版本注册与回退继续使用相同协议。
