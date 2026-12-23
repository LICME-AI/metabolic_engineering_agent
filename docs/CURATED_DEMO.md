# Curated Demo Library

## Recommendation

最初 12 篇适合快速演示。应用户扩充要求，当前采用 **24 篇、66 条精选记录**，保留原 12 篇的全部 51 条记录。新增论文按记录完整度筛选，每篇实际留下 1 至 3 条；不设统一条数下限。数量依据覆盖和核验成本决定，没有通用的行业定额。

通常应区分可读的展示样例、开发回归集和独立评测集。展示样例可以主动挑信息较完整的案例；评测应包含正常、缺失、歧义和失败输入，并保留人工核验的参考答案。不能用精选展示效果估计全库准确率。参考 [LangSmith evaluation types](https://docs.langchain.com/langsmith/evaluation-types)。

## Installed Dataset

日期：2026-12-06。页面标题为“Neo4j 精选样例库”。当前固定版本为 `kge_v1_f43f3acd6746c02c` / `kgq_v2_94d91bc0162d5f37`，展示 schema 为 `demo_72ee60d2e8718ddc`。

实际包含 **24 篇文献、66 条记录、70 项来源绑定测量、463 条字段证据、235 个实体和 3361 个原文片段**。记录数是抽取记录数，不是独立实验次数。实体包括权威身份、来源范围身份及未解析/歧义提及，不能将实体总数理解为全部已归一化。

## Selection

从正式版本的冻结测量索引筛选 titer、yield、productivity。测量必须满足 source_supported、point_as_reported、context_supported_metric，并有真实数值、原报单位及原文定位。核验冻结分片和来源 SHA-256，保留原始记录及展示索引到原测量索引的映射。原文按 Unicode 字符偏移定位，空白规范化只用于匹配，不改原文。标题使用公开 DOI 元数据校对，不修改科学字段。

不按产量大小、期刊声望或发表年份排名。优先宿主、产物、干预、条件等信息较完整的生产研究，同时覆盖不同工业宿主。严格排除已有 validation / development 论文；冻结 packet 中的 validation / pilot 不作候选。

为减少重复卡片，同一论文中同一报告菌株、指标、数值和单位只选一张较完整的卡片。该规则只控制展示多样性，不认定这些抽取来自同一个实验，也不删除或合并图谱记录。来源不一致的记录不混入同一论文展示。

宿主和产物筛选分组仅采用本次正式身份决定中的 resolved_reference 名称。原报字段保持不变；resolved_scoped_identity 保持范围身份，歧义与未解析不提升状态。所有记录继续标记信息不完整、未经独立科学验收。

## Expansion Screening

新增 12 篇共 15 条记录。先从上一轮冻结候选中比较字段覆盖、培养条件和非空叶子，再检查来源定位、同文献重复卡片、公开 DOI 标题和正式图谱原载荷。新增项通过显式记录 allowlist 冻结，构建时重新执行完整度门槛，不能自动混入同论文的稀疏记录。

每条新增记录需要覆盖 9 类字段：宿主、菌株、产物、基因、操作、培养条件、测量、对照、结果。培养条件的碳源、培养基、温度、pH、时长、通气和氮源中至少 5 类真实非空。非空叶子比例门槛为 55%；实际新增记录为 **56.25% 至 68.00%**。叶子统计遵循 `kb/labels.py`，排除来源等元字段和 evidence_spans；嵌套全空的条件对象算缺失，数值零算已知。温度、pH 和时长只有单位、没有数值时同样算条件缺失。

9 类覆盖表示每类至少有内容，不表示所有细字段填满，更不代表科学正确率。新增条目的原文数值、单位和绑定关系已回查，其他原报字段仍保留未独立科学验收状态。新增产品包括 D-乳酸、PHB、香草酸、5-酮果糖、L-鸟氨酸、5-ALA 和核黄素等；规范化宿主分组由 6 个扩到 8 个，增加 Pseudomonas putida 和 Gluconobacter oxydans。

新增 12 个 DOI 中 8 个成功取得公开 Crossref 元数据；另 4 个请求返回限流，未重试，沿用已核验冻结原文标题。有一条 Crossref 标题的内联斜体导致词间空格缺失，展示采用冻结标题，原返回标题保留在 metadata 中。某篇正式原记录直接引用冻结 main.md，资产 sidecar 不存在；以已校验的原文供阅读和定位，缺失页码/资产元信息不补造。

一篇字段较完整的 SAA 文献在身份检查中撤出。该记录的原产物名为 SAA，正式身份为 `ModelSEED:cpd11609`，显示名仅为 `A`，不满足清晰展示要求。这里只记录显示身份的可疑点，不判定科学事实，也不修改图谱；以 D-乳酸文献替换。排除明细在任务 `work/identity-exclusion.json`。

## Papers

| Case | Host / Product | Records | Set | Paper |
| --- | --- | ---: | --- | --- |
| P12194 | E. coli / Escherichia coli · GlcNAc / GlcNAc (N-acetylglucosamine) / N-acetylglucosamine (GlcNAc) | 4 | Original | [Synergistic utilization of carbon sources for efficient biosynthesis of N-acetylglucosamine](https://doi.org/10.1016/j.gce.2022.04.001) |
| P19411 | Escherichia coli · 3-hydroxypropionic acid (3HP) | 7 | Original | [Efficient production of 3-hydroxypropionate from fatty acids feedstock in Escherichia coli](https://doi.org/10.1016/j.ymben.2018.10.003) |
| P58298 | Escherichia coli · n-butanol | 5 | Original | [Systematic engineering of the central metabolism in Escherichia coli for effective production of n-butanol](https://doi.org/10.1186/s13068-016-0467-4) |
| P23102 | Yarrowia lipolytica · 2-phenylethanol (2-PE) / p-coumaric acid | 4 | Original | [Engineering Yarrowia lipolytica as a Chassis for De Novo Synthesis of Five Aromatic-Derived Natural Products and Chemicals](https://doi.org/10.1021/acssynbio.0c00185) |
| P66109 | Corynebacterium glutamicum · shikimate | 5 | Original | [The effect on shikimate production by deleting iolR and metabolic engineering in PTS deficient Corynebacterium glutamicum strain](https://doi.org/10.3389/fbioe.2025.1616558) |
| P19609 | Saccharomyces cerevisiae · sclareol | 4 | Original | [Engineering yeast for high-level production of diterpenoid sclareol](https://doi.org/10.1016/j.ymben.2022.11.002) |
| P19385 | Corynebacterium glutamicum · 3-hydroxypropionic acid (3-HP) | 4 | Original | [Engineering Corynebacterium glutamicum for the efficient production of 3-hydroxypropionic acid from glucose via the β-alanine pathway](https://doi.org/10.1016/j.synbio.2024.06.003) |
| P58921 | Yarrowia lipolytica · β-farnesene | 4 | Original | [Engineering Yarrowia lipolytica for the sustainable production of β-farnesene from waste oil feedstock](https://doi.org/10.1186/s13068-022-02201-2) |
| P3409 | Saccharomyces cerevisiae · lycopene | 4 | Original | [Multiple metabolic engineering of Saccharomyces cerevisiae for the production of lycopene](https://doi.org/10.1002/fbe2.12108) |
| P19427 | Yarrowia lipolytica · astaxanthin / β-carotene | 4 | Original | [Efficient production of astaxanthin in Yarrowia lipolytica through metabolic and enzyme engineering](https://doi.org/10.1016/j.synbio.2025.02.014) |
| P66026 | Zymomonas mobilis · β-farnesene | 3 | Original | [Systematic metabolic engineering of Zymomonas mobilis for β-farnesene production](https://doi.org/10.3389/fbioe.2024.1392556) |
| P49846 | Myceliophthora thermophila · fumaric acid | 3 | Original | [Metabolic engineering of the thermophilic filamentous fungus Myceliophthora thermophila to produce fumaric acid](https://doi.org/10.1186/s13068-018-1319-1) |
| P19473 | Escherichia coli · D-lactate | 3 | Added | [Malic enzyme-based system for transhydrogenation between nicotinamide cofactors](https://doi.org/10.1016/j.synbio.2025.08.009) |
| P10389 | Pseudomonas putida · 1,6-hexanediol | 1 | Added | [Microbial production of medium-chain-length α, ω-diols via two-stage process under mild conditions](https://doi.org/10.1016/j.biortech.2022.127111) |
| P63158 | Escherichia coli · (Z,Z)-farnesol (Z,Z-FOH) | 1 | Added | [Metabolic Engineering for Efficient Production of Z,Z-Farnesol in E. coli](https://doi.org/10.3390/microorganisms11061583) |
| P69811 | Corynebacterium glutamicum · 3-HP / 3-hydroxypropionic acid (3-HP) | 2 | Added | [Engineering Corynebacterium glutamicum for the Efficient Production of 3-Hydroxypropionic Acid from a Mixture of Glucose and Acetate via the Malonyl-CoA Pathway](https://doi.org/10.3390/catal10020203) |
| P53546 | Escherichia coli · poly(3-hydroxybutyrate) (PHB) / poly(hydroxybutyrate) (PHB) | 1 | Added | [Enhancing the Glucose Flux of an Engineered EP-Bifido Pathway for High Poly(Hydroxybutyrate) Yield Production](https://doi.org/10.3389/fbioe.2020.517336) |
| P56442 | Gluconobacter oxydans · 5-ketofructose (5-KF) | 1 | Added | [Novel plasmid-free Gluconobacter oxydans strains for production of the natural sweetener 5-ketofructose](https://doi.org/10.1186/s12934-020-01310-7) |
| P6400 | Corynebacterium crenatum · L-ornithine | 1 | Added | [Improved l-ornithine production in Corynebacterium crenatum by introducing an artificial linear transacetylation pathway](https://doi.org/10.1007/s10295-018-2037-1) |
| P49948 | Corynebacterium glutamicum · 5-aminolevulinic acid (5-ALA) | 1 | Added | [Efficient bioproduction of 5-aminolevulinic acid, a promising biostimulant and nutrient, from renewable bioresources by engineered Corynebacterium glutamicum](https://doi.org/10.1186/s13068-020-01685-0) |
| P48007 | Escherichia coli · l-malate | 1 | Added | [Metabolic engineering of Escherichia coli for l-malate production anaerobically](https://doi.org/10.1186/s12934-020-01422-0) |
| P18144 | Pseudomonas putida · vanillic acid | 1 | Added | [Engineering mixed sugar metabolic channels in Pseudomonas putida to produce vanillic acid](https://doi.org/10.1016/j.synbio.2025.10.002) |
| P56858 | Yarrowia lipolytica · odd-chain fatty acids (OCFAs) | 1 | Added | [Genetic inactivation of the Carnitine/Acetyl-Carnitine mitochondrial carrier of Yarrowia lipolytica leads to enhanced odd-chain fatty acid production](https://doi.org/10.1186/s12934-023-02137-8) |
| P18059 | Escherichia coli · Riboflavin / riboflavin | 1 | Added | [Construction of antibiotic-free riboflavin producer in Escherichia coli by metabolic engineering strategies with a plasmid stabilization system](https://doi.org/10.1016/j.synbio.2024.12.001) |

## Validation

60 项单元/契约测试通过，覆盖来源哈希错误、Unicode/CRLF 定位、零值与缺失区分、ND 排除、测量与原记录不一致、生成内容拒绝、验证集隔离、显示重复选择及引用版本路由。

完整 Neo4j 只读回查了 66 条原记录、70 项测量和 382 条实体身份决定。读取事务检查更新计数并回滚；发布指针在读取前后保持相同。验证回执不是独立科学验收。

在线验收逐条检查 24 篇论文、66 条记录、463 个字段证据切片和 70 项测量，覆盖检索、实体详情、完整度和原文定位。原有 51 条精选记录的字段完全一致，7 条历史引用正常，原有 38 张表的行数和内容摘要不变。实际回执见本次任务 outputs/live-acceptance.json。

浏览器已检查 24 篇首页、新增香草酸记录详情和直接冻结原文的阅读器，无页面脚本错误。首页明确标出精选展示，数值和单位正常出现。没有安装新包或调用付费模型。原始 mock 模型仍开启，本次结果不证明真实模型的科研问答质量。

新库没有预置向量，采用全文/关键词检索。未伪用旧库向量，也未启用付费重编码。原图谱的动态查询和本地固定展示库是两个入口；维护者切换 Neo4j 正式版本不会悄悄重制或切换这份精选样例。

## Reproduce and Rollback

固定清单：`configs/demo-selection.json`。`app/demo/screening.py` 定义新增记录完整度门槛。候选盘点、来源校验、身份投影和入库实现分别位于 `app/demo/profile.py`、`build.py`、`identities.py`、`install.py`。私有路径通过命令参数或服务器配置传入，连接凭据不进入仓库。

运行 `scripts/curate_demo.py --help` 查看构建/入库参数。每次构建必须使用新目录。先以项目独立环境构建，再使用已有 KG 查询环境运行 `scripts/verify_demo_graph.py` 回读，最后在项目独立环境执行 `curate_demo.py --install`。入库前核对回执和文件指纹；同名 schema 只允许复用完全相同的安装回执，不覆盖已有数据。原始材料及当前数据位于忽略的 `data/curated_demo/expanded_24_v3/`，需要单独备份。

当前仅将私有 `configs/server.env` 的 `DEMO_KB_SCHEMA` 指向新 schema。回退时将其改为 `public`，在应用无活跃运行时用 `bash scripts/server.sh stop` 和 `bash scripts/server.sh start` 重新加载。原有 18 篇、523 条包内样例、上一版 12 篇精选及历史引用始终保留。回退到上一版精选可将配置设为 `demo_8509fa0b7c9ca0b0` 后重新加载。配置备份在忽略的 `outputs/server/backups/`，权限为 0600。

旧引用缺少 schema 字段时回读 public；新引用保存来源 schema，引用标识同时包含 schema，避免不同展示版本复用同一编号载荷。显式打开旧记录或论文时允许回读 public；列表和检索不混入旧样例。前端分发包缺少可编辑源码，因此仅维护 `scripts/patch_demo_copy.py` 的有界文案补丁，保持原布局，无版本切换按钮。

验收材料位于 `/data/m252712062/working_dir/metabolic_agent_demo_expansion_20261206/outputs/`。本次没有自动提交或推送 Git。
