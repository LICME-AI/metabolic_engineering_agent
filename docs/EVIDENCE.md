# 原文引句、提取位置与统计

全量提取的证据粒度是记录内的主张与引句。`source_location`保留章节、段落、表格、图片、补充材料及其他已有位置描述。记录来源可追溯、引句可定位和科学字段已获独立支持是不同条件，接口和页面不会将它们合并为一个“已验证”状态。

## 展示和Agent

- 详情的`reported_evidence`包含稳定ID、原始数组位置、quote、claim、source_location、location_label及已有提取附注；原始fields仍保留。单个证据对象作为索引0的兼容视图展示，不改写原数据。
- `evidence_status`返回明确的codes、messages和quote_count。没有引句、单对象、非对象元素、空引句和缺失位置分别报告；缺口不等于整篇论文没有相关证据。
- 原文定位优先完全匹配，然后仅处理空白、Markdown转义和列明的公式排版。省略引句须按顺序匹配各段且总跨度不超过6000字符。回传实际原文切片与原坐标，不生成替代引句。
- 引句未匹配时可根据原始章节或表图编号给出阅读候选，此时`verified=false`。未纳入当前正式原文阅读范围的论文仍展示已有提取引句和位置，不扩大正式语料范围。
- `kb_get_record`保留全部已提取科学字段，分页提供主张、引句和位置；`kb_read_evidence`读取完整引句及来源窗口。冻结引用保存当时的证据、来源、版本和匹配状态，切版后不从活动版本重写。

## 真实计数口径

`counts.reported_evidence`是非空字符串quote条目总数，按记录计数并保留重复提取，不是去重原句数。`records_with_reported_evidence`是至少含一条该引句的记录数。`field_evidence`继续保留旧含义，未做逐字段绑定时为null；首页与统计视图不会把未汇总值显示为0。

数组中的非对象元素和空quote不计数；单对象格式只作为一条候选证据，不能使用其对象键数充当条目数。精选筛选使用独立的featured汇总，不显示全库数量。存在异常的记录保留在正常分页中并单独标记。

## 构建与归一化版本切换

先按[FULL_LIBRARY.md](FULL_LIBRARY.md)准备指定科学/实体版本的完整索引，再生成小型只读汇总：

```bash
python scripts/build_library_evidence.py \
  --catalog /approved/fixed-index/final-manifest.json \
  --output /approved/derived-storage/new-evidence-release \
  --seconds 900
```

这些是操作者提供的占位路径。输出目录不能已有同名发布文件；输入索引和原始抽取物仅以只读方式访问。进程单线程，CLI将虚拟内存限制为512MiB，默认15分钟，汇总文件最多16MiB。读取源记录并逐个对账原始ID/SHA，生成`evidence-summary.json`与引用现有大索引的新`manifest.json`，不复制大索引或原库。

发布时将新manifest传给现有`knowledge_release.py prepare --catalog`流程。汇总绑定索引SHA、input_identity和quality/entity版本，校验失败拒绝发布或读取；不因实体活动指针改变而自动混版。后续新归一化版本按同样入口重建对应汇总，不需改变UI或Agent代码。旧无汇总manifest仍可读取，但计数显示未汇总。

汇总工件列入Bundle的哈希工件清单；新旧Worker和Bundle分别保留，候选测试期间不激活生产注册项。业务服务发布沿用排空、交接、数据保护和回退流程。

## 验收

离线测试覆盖两种证据结构、空值/异常、零值、章节表图位置保留、原文坐标、候选不冒充匹配、Agent分页和无来源时的引用边界。另需在隔离环境核对实际原始样本、全量汇总、桌面/移动浏览器及受影响Agent任务。真实模型评测必须另有明确预算，不能由单测通过代替。
