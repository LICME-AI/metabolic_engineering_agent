# Knowledge Releases

知识发布与应用代码发布分开。一个不可变 Bundle 固定科学基线、实体身份层、语料、展示视图和读取代码；私有 worker 地址及凭据不属于公开清单。实体归一化工作流发布新版，不会自动推进 Agent 的生产版本。

当前支持**同一科学基线上的实体版本切换**。科学基线、原始记录摘要或论文/记录数改变时，启用会拒绝，须另行设计数据迁移。正式上游的 accepted 状态属于发布准入，不能表述为全部实体科学正确。

## Artifacts And Processes

每版独立 worker 使用固定指针快照、独立配置与冻结 Python 读取代码。首次准备保持原 corpus profile 的原始字节和指纹；通过 CORPUS_POINTER_SNAPSHOT 读取相同 SHA 的冻结指针。后续实体版本获得新 profile 指纹，不改写原文件。

大文件只读引用，不复制全库。原始记录、科学基线、语料和旧版实体决定必须继续保留且不可原位改写。准备和启用会核对摘要；读取适配器继续执行上游冻结资源检查，且检查所选 KGIRelease 的 accepted 状态、清单摘要和科学基线。它不依赖全局 entity-current 仍指向这一版，也不修改该指针。

全局科学基线变化仍可能使旧读取失败，这超出本次实体层切换的保证。不要删除旧 Neo4j 发布节点、决定数据库或来源文件；回退并不能恢复已撤下的资源。

## Local Operator Workflow

使用已存在的项目 Python 环境。参数中的私有目录由操作者选择，配置须为 0600，目录须仅所有者可访问。以下命令只准备或操作指定的本地注册目录，不安装依赖、不修改 Git、不改图谱，不自动启动服务。

```bash
python scripts/knowledge_release.py prepare \
  --source-config "$KNOWLEDGE_CONFIG" --pointer "$ACCEPTED_POINTER" \
  --root "$PREPARED_ROOT" --port "$WORKER_PORT" --query-python "$GRAPH_PYTHON"
```

命令输出 release_id。对应新目录中有 manifest.json、runtime.json、prepared.json、worker.env、冻结指针与代码；勿上传这些私有运行工件。prepare 不登记、不启用。对应展示库的 demo_manifest 必须声明相同实体版和科学版，不能给旧展示结果换一个新版标签。

```bash
python scripts/knowledge_release.py stage \
  --registry "$REGISTRY" --prepared "$PREPARED_DIRECTORY" --auth-config "$KNOWLEDGE_CONFIG"

python "$PREPARED_DIRECTORY/code/scripts/knowledge_api.py" \
  --config "$PREPARED_DIRECTORY/worker.env" --port "$WORKER_PORT"

python scripts/knowledge_release.py check \
  --registry "$REGISTRY" --release "$RELEASE_ID"
```

worker 应由服务管理器持久运行，使用准备时的同一端口。check 重新检查工件、只读数据库、版本、实际图谱搜索和记录、原文 SHA、展示查询。它不写注册目录，也不调用模型。验收用 glucose 和 coumaric 作为当前库中存在的固定样本词；数据范围不包含它们的迁移需要另行约定验收集。

```bash
python scripts/knowledge_release.py status --registry "$REGISTRY"
python scripts/knowledge_release.py activate \
  --registry "$REGISTRY" --release "$RELEASE_ID" --expected-generation "$GENERATION"

python scripts/knowledge_gateway.py --registry "$REGISTRY" \
  --auth-config "$KNOWLEDGE_CONFIG" --port "$GATEWAY_PORT"
```

activate 在文件锁内再次做真实验收，校验 generation 后原子替换生产指针，保存历史。两个操作者从相同 generation 出发时只有一个成功；失败时活动指针不变。gateway 仅读取注册表，不提供 HTTP 发布、启用或回退接口。登记时绑定网关凭据的受控配置及摘要；预检使用实际转发凭据，配置被换钥则拒绝发布。服务 token 不随数据发布重新生成，换钥须另做受控迁移。

```bash
python scripts/knowledge_release.py rollback \
  --registry "$REGISTRY" --release "$OLD_RELEASE_ID" --expected-generation "$GENERATION"
```

回退只能选择曾启用且仍保留的版本，并重新验收，不是盲目指针回写。旧 worker 应继续运行，直到确认没有旧版问答或历史读取需求；本工具不自动停止、清理或删除旧工件。

## Consumer Contract

gateway 的 v1/query 按请求的固定 pins 找首次发布的匹配版本，兼容现有客户端；相同 pins 的新 reader 不会隐式替换其绑定。v2/query 另外必须携带 release_id，由实际 worker 自报完整身份并核对，支持显式选择同 pins 的不同 reader。两者都核对版本、操作、schema 和内容哈希。v2只读所选展示视图，不做public样例回退；v1保留旧兼容行为。

KNOWLEDGE_RELEASE_MODE 默认为 pinned，保留原固定配置行为。显式启用 registry 后，Agent 在问答真正开始时获取一次 Bundle，所有 MCP 回调和核验沿用同版；运行快照、统计和新引用保存版本身份。不同版本的同一记录使用不同引用身份，旧引用继续离线回放。

页面 API 的一次请求绑定同版，可在请求头 X-Knowledge-Release 显式选择已发布保留版本。登录后 GET /api/knowledge/release 返回安全清单；前端后续全量接入应在一个浏览会话内保留这个 ID，传给其相关请求，刷新时再选择新版本。全量页面在浏览会话内显式携带该ID；旧精选发布使用兼容页面。详见[FULL_LIBRARY.md](FULL_LIBRARY.md)。

## Release Order

先在测试主机准备候选及独立业务数据库，用新旧接口、模拟问答、引用回放、并发发布与回退验收。再经 GitHub 同步固定代码版本，最后更新生产。数据、数据库和凭据不通过 GitHub 传输。

生产更新须保留账号、业务库、上传文件、原服务及回退配置。现有应用启动会将活动任务标为中断，因此不能直接启动第二个共享生产数据库的后端。先让新请求等待、排空旧入口与任务，并检查CompareBatch.status=running的后台批次全部结束；两个问题之间的Run计数为零不代表空闲。再进行可回退交接；不具备条件时不强行重启。全量页面接入按[FULL_LIBRARY.md](FULL_LIBRARY.md)独立验收；新实体版本的真实科学验收属于上游归一化发布工作。

## Verification

离线测试入口：scripts/run_unit_tests.py。发布、网关、固定读取、跨线程上下文、历史快照和工件负例在 tests/test_*release*.py、test_pinned_entity_reader.py、test_corpus_snapshot.py。

合成双版本测试证明路由和状态机；当前真实版测试证明已有资源可读。尚未提供的新实体正式产物必须在发布时重新验收，不能用合成测试替代。
