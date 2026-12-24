# Metabolic Agent Guide

[项目首页](../README.md) · [在线工作台](https://www.metabolicagent.com.cn/) · [离线示例](#offline-example) · [开发与测试](#development)

## Evidence Workflow

在「全量知识库」中按宿主、产物或关键词筛选论文。选中一篇后点击「就这篇提问」，请智能体同时给出实验结果、单位、对照和原句。比较多篇论文时，先核对测量对象和实验条件，再决定哪些数值可以放在一起。

下图展示一次涉及多源取证和报告导出的任务。智能体按问题和检索模式选择步骤。启用知识发布服务后，检索与原文核对使用固定的知识版本。

<p align="center">
  <img src="assets/agent-workflow.svg" alt="Metabolic Agent 端到端可验证科研取证闭环" width="100%">
</p>

### Search and citations

[科学术语检索](scientific-search.md)列出了位置记号、短语、数值与单位、角色限定和前缀检索的用法。例如，`"6.2 mM"` 用于核对数值与单位，`C16:1 n-7` 则保留双键位置信息。相关实现见 [`notation.py`](../metabolic-agent/backend/app/library/notation.py)。

回答中的 `[E1]` 指向知识库证据，`[M1]` 指向用户上传的材料。点击引用可以查看出处。需要进一步核对时，打开「查看完整记录」，选择「核对这条引句的原文」。

<p align="center">
  <img src="assets/quote-match.svg" alt="引句定位示意：示例数据中的乳酸浓度为 6.2 ± 0.23 mM，点击 E1 可查看对应原句" width="100%">
</p>

上图使用模拟数据。[引句定位器](../metabolic-agent/backend/app/library/quote_location.py)可以识别部分公式排版差异。如果只匹配到章节或表格编号，系统会将位置标为候选。引用数值前仍需检查上下文、表格行列和单位。详见[原文定位](EVIDENCE.md)。

### Citation review

启用核验后，系统可从正常完成的回答中抽取最多 8 条关键判断，按所引证据标注支持程度。模型给出的标签用于辅助复核。只有原句中明确报告的字段能直接从该句得到支持。

| 状态 | 解读 |
| --- | --- |
| `supported` | 引用内容明确支持这条判断 |
| `partial` | 只支持其中一部分，或表述超过了原文范围 |
| `unsupported` | 引用内容与判断不符或无法提供支持 |
| `unchecked` | 缺少引用编号、片段不完整或未能核对 |

### Evidence matrix

点击「加入证据夹」保存记录。对比矩阵包含宿主、菌株、目标产物、基因改造、改造类型、培养条件、测量指标、数值和对照。标为「未提取」的字段不能按零处理，也无法据此断定原论文没有报告。整理后可将记录和批注导出为 Markdown 或 Word 报告。

## Retrieval Comparison

在「检索对照」中输入同一个问题，比较三组回答和引用。运行对照会消耗站点模型额度。批量任务最多接受 30 个问题，结果可导出为 CSV。

| 模式 | 可用信息 |
| --- | --- |
| `none` | 不查询知识库 |
| `text` | 使用文本检索 |
| `hybrid` | 在文本检索基础上，按配置使用图谱和结构化记录 |

<p align="center">
  <img src="assets/comparison-showcase.svg" alt="三路检索对照与 9 维证据对比矩阵" width="100%">
</p>

图中展示的是模拟数据。比较各组结果时，可并排查看引用数量、模型核验支持率、耗时及 Token 消耗，也可选择其中一组继续追问。

核验支持率为 `supported` 占已核验判断的比例，分母排除 `unchecked`。没有可核验判断时，该比例无定义。仅凭这个指标无法确定知识图谱能否提高策略设计质量。

## Working Modes

| 能力维度 | 问答模式（QA Mode） | 任务模式（Task Mode） |
| :--- | :--- | :--- |
| **定位与场景** | 文献速查、单篇精读、通路与策略循证问答 | 发酵数据表统计、跨文献数据清洗、科研绘图与成文报告交付 |
| **沙箱与执行权限** | 运行器采用只读权限，允许调用已授权的查询工具 | 独立工作区沙箱（`local` / `docker` 驱动，支持运行 Python/pandas 等脚本） |
| **用户材料处理** | 通过 `material_read` 文本抽取或看图模型转述 | 除 `material_read` 外，材料也可从工作区读取，路径为 `inputs/` |
| **交付形式** | 带可点击 `[E#]` / `[M#]` 引用与核验结果的流式答复 | 除答复外，可导出 `outputs/` 生成的表格、图表与文档 |

在任务模式下，系统将材料复制到工作区的 `inputs/`。看图模型提供的文字转述可帮助查找线索，关键数值仍需对照原图。用户明确要求保存偏好时，`memory_save` 支持用户、项目和会话三种作用域。

## Skills

首次启动时，[`skills_seed.py`](../metabolic-agent/backend/app/agent/skills_seed.py) 提供五项初始技能。管理员可以在后台编辑，每次保存都会生成新版本。

| 标识 | 用途 |
| --- | --- |
| `kb-retrieval` | 拆分检索问题，整理相关记录和相互矛盾的证据。 |
| `paper-reading` | 围绕单篇论文核对研究问题、方法、结果和局限。 |
| `evidence-compare` | 按指标、单位和对照比较研究，区分原文证据与推断。 |
| `table-analysis` | 检查表格缺失值，在任务模式下使用 Python 统计和绘图。 |
| `report-writing` | 根据多篇论文及用户材料整理报告。 |

## MCP Tools

下表列出 16 项常规工具。可用范围由检索模式和服务配置共同决定。即使选择了 `hybrid`，图谱和正式语料工具仍需启用相应服务。

| 工具与开放模式 | 功能说明 |
| :--- | :--- |
| `kb_overview`<br><sub>text / hybrid</sub> | **全量知识库** · 一键获取知识库概况，查看已汇总的记录数量与分布 |
| `kb_search`<br><sub>text / hybrid</sub> | **全量知识库** · 检索论文原文片段与实验记录摘要，支持科学记号与角色前缀 |
| `kb_read_source`<br><sub>text / hybrid</sub> | **全量知识库** · 按行号或字符区间回读论文完整原文上下文（单次上限 6,000 字） |
| `kb_find_records`<br><sub>hybrid</sub> | **全量知识库** · 按宿主、产物、基因、改造操作、论文等多维条件分页筛选结构化记录 |
| `kb_get_record`<br><sub>hybrid</sub> | **全量知识库** · 查看单条实验记录完整字段、V7.8 身份链接、表格核对意见与主张引句 |
| `kb_read_evidence`<br><sub>hybrid</sub> | **全量知识库** · 读取单条完整引句并在固定版本原文中定位坐标与来源窗口 |
| `kb_entity`<br><sub>hybrid</sub> | **全量知识库** · 查询化合物、基因、酶、通路、菌种的别名、图谱断言与关联记录 |
| `neo4j_search`<br><sub>hybrid</sub> | **正式图谱/语料** · 查询固定版本正式 Neo4j 实体、来源提及与关系类型（保留歧义） |
| `neo4j_read_record`<br><sub>hybrid</sub> | **正式图谱/语料** · 只读回查固定版本 Neo4j 原始实验记录、测量值与归一化视图 |
| `neo4j_status`<br><sub>hybrid</sub> | **正式图谱/语料** · 检查外部只读 Neo4j 连接状态与锁定的实体/科学双版本号 |
| `corpus_find_papers`<br><sub>hybrid</sub> | **正式图谱/语料** · 在 43,178 篇正式语料交集中按标题关键词、DOI 或编号发现论文 |
| `corpus_read_source`<br><sub>hybrid</sub> | **正式图谱/语料** · 核验来源 SHA-256 后按词/行号/字符续读正式原文，含大纲与参考文献标记 |
| `evidence_list`<br><sub>text / hybrid</sub> | **证据夹与材料** · 读取当前项目证据夹中收藏的实验记录、原文片段、论文与用户批注 |
| `material_list`<br><sub>全部</sub> | **证据夹与材料** · 列出当前项目与会话已上传的全部参考材料文件 |
| `material_read`<br><sub>全部</sub> | **证据夹与材料** · 分段读取 PDF/Office/CSV/文本，或调用看图模型转述科研图片并登记 `[M#]` |
| `memory_save`<br><sub>全部</sub> | **长期科研记忆** · 按用户要求将长期偏好或课题背景写入用户/项目/会话三级记忆 |

本地语义检索还可配置 `neo4j_semantic_search` 和 `neo4j_read_passage`。详见[非向量检索](NONVECTOR.md)和[语义检索](SEMANTIC.md)。

## Offline Example

在仓库根目录使用 Bash 和 Python 3.11 运行以下示例。示例使用模拟数据，只依赖标准库，无需模型服务或数据库。

```bash
PYTHONPATH=metabolic-agent/backend python - <<'PY'
from decimal import Decimal
from app.library.quote_location import locate_quote
from app.library.notation import Lipid, LIPID, Measure

# 1. 引句定位：兼容 LaTeX 公式排版差异，比较数值发生变化时的结果
source = r"The lactate concentration was $6.2 \pm 0.23$ mM."
quote = "The lactate concentration was 6.2 ± 0.23 mM."
match = locate_quote(source, quote)
print("匹配方式:", match["method"])
print("原文切片:", source[match["start"]:match["end"]])
print("篡改数值:", locate_quote(source, quote.replace("6.2", "9.2")))

# 2. 科学记号：核对脂质双键位点与单位，不混淆 n-7 与 n-9
lipid = Lipid.from_match(LIPID.search("C16:1 n-7"))
print("匹配 16:1ω-7:", lipid.matches("palmitoleic acid (16:1ω-7) increased"))
print("排斥 C16:1 n-9:", lipid.matches("C16:1 n-9"))
print("数值量纲核验:", Measure(Decimal("6.2"), "mM").in_text(source))
PY
```

运行后应看到以下输出。

```text
匹配方式: format_normalized_quote
原文切片: The lactate concentration was $6.2 \pm 0.23$ mM.
篡改数值: None
匹配 16:1ω-7: True
排斥 C16:1 n-9: False
数值量纲核验: True
```

更多边界用例见 [`tests/test_library_evidence.py`](../tests/test_library_evidence.py) 与 [`tests/test_scientific_search.py`](../tests/test_scientific_search.py)。

## Architecture

Metabolic Agent 支持将**业务应用与只读知识服务**部署在不同主机上。业务主机保存账号、会话和引用，知识主机提供按版本发布的图谱、实验记录和原文。

<p align="center">
  <img src="assets/architecture.svg" alt="Metabolic Agent 双主机解耦与版本受控系统架构" width="100%">
</p>

[模型网关](../ARCHITECTURE.md)转发模型调用，Agent 子进程使用单次运行的内部令牌。[只读知识服务](KNOWLEDGE_API.md)提供 19 项核心操作，另有 `library.browse`。启用[知识版本管理](KNOWLEDGE_RELEASES.md)后，检索与原文读取使用固定版本。历史引用和收藏优先回放已保存的证据快照。

### Code map

后端路径相对于 `metabolic-agent/backend/app/`，前端路径相对于 `metabolic-agent/`。

| 模块路径 | 核心职责 |
| :--- | :--- |
| [`main.py`](../metabolic-agent/backend/app/main.py) | FastAPI 应用入口、生命周期管理、路由装配与 SPA 静态托管 |
| [`agent/manager.py`](../metabolic-agent/backend/app/agent/manager.py) | 运行编排、并发排队调度、会话恢复、引用清洗与后置核验编排 |
| [`agent/tools.py`](../metabolic-agent/backend/app/agent/tools.py) | MCP 后端工具注册、证据编号登记（`[E#]`/`[M#]`）与多模态看图缓存 |
| [`agent/verify.py`](../metabolic-agent/backend/app/agent/verify.py) | 按四种状态核验引用，生成最多 3 条推荐追问 |
| [`library/`](../metabolic-agent/backend/app/library/) | 全量知识查询计划、科学记号校验、引句坐标定位与 V7.8 核查版读取 |
| [`knowledge/releases/`](../metabolic-agent/backend/app/knowledge/releases/) | 不可变知识包 Bundle、注册状态机、只读网关与会话级版本固定 |
| [`routers/evidence.py`](../metabolic-agent/backend/app/routers/evidence.py) | 证据夹管理、9 维对比矩阵、信息缺口统计与 Markdown / Word 报告导出 |
| [`routers/compare.py`](../metabolic-agent/backend/app/routers/compare.py) | 三路检索对照、30 题批量队列执行、分支采纳与 CSV 导出 |
| [`frontend/library/`](../metabolic-agent/frontend/library/) | 可编辑 React 全量知识浏览、核查版视图、证据快照与默认模型组件 |

## Deployment

在 Linux 上按[启动指南](SERVER.md)安装依赖并准备配置。仓库的[配置模板](../configs/server.env.example)默认使用模拟模式。运行以下命令前，请先激活相应的 Python 3.11 Conda 环境，安装 tmux，并完成数据库、模型和知识服务配置。

```bash
export METABOLIC_CONDA_PREFIX="$CONDA_PREFIX"
bash scripts/server.sh start
bash scripts/server.sh status
curl --fail http://127.0.0.1:8000/api/health
```

- **数据准备**　[全量索引](FULL_LIBRARY.md) · [V7.8 核查版](AUDITED_LIBRARY.md) · [Neo4j 图谱](NEO4J.md)
- **模型与部署**　[模型接入](KIMI.md) · [默认模型](../ARCHITECTURE.md#站点默认模型) · [Nginx 与 systemd](DEPLOYMENT.md) · [HTTP 兼容性](BROWSER_HTTP_COMPAT.md)
- **Windows**　使用包含内置 Python 的完整便携包时可运行 [`start.bat`](../metabolic-agent/start.bat)。仓库不含该运行时，详见[便携版说明](../metabolic-agent/README.txt)。

## Development

从仓库根目录运行与 [CI](../.github/workflows/ci.yml) 一致的离线测试。

```bash
python -m pip install -r requirements-server.txt
python scripts/run_unit_tests.py --output outputs/ci/unit.json
```

如修改了前端知识库组件，可用 `python scripts/build_library_frontend.py` 重建。详见[前端构建说明](../ARCHITECTURE.md#full-library)。
