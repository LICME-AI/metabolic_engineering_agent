<p align="center">
  <img src="docs/assets/metabolic-agent.svg" width="96" height="96" alt="Metabolic Agent">
</p>

<h1 align="center">Metabolic Agent</h1>

<p align="center">
  <strong>代谢工程文献研究助手</strong><br>
  从回答中的实验数值，追溯到论文原句。
</p>

<p align="center">
  <a href="#使用示例">使用示例</a> ·
  <a href="#离线试用">离线试用</a> ·
  <a href="#部署与开发">部署与开发</a> ·
  <a href="ARCHITECTURE.md">系统架构</a>
</p>

![知识图谱引导的代谢工程智能体研究路线。智能体借助代谢知识图谱分析候选增产策略，拟在裂殖壶菌油脂和大肠杆菌番茄红素生产中验证。](docs/assets/research-map.png)

Metabolic Agent 帮助研究者检索代谢工程文献、核对实验数据并整理证据。你可以按宿主或产物筛选论文，围绕单篇论文提问，或把不同研究的实验记录并排列出，逐项核对指标、单位和对照。

[全量知识库](docs/FULL_LIBRARY.md)的基准版本收录 **46,174 篇论文**和 **816,767 条自动提取的实验记录**，其中 **43,178 篇论文**可查阅原文。仓库提供应用代码和测试，论文、数据库和索引需另行准备。

## 使用示例

> 文中的乳酸浓度是作者实测的，还是引自其他研究？请给出原句，保留单位和误差项。

1. 在「全量知识库」中检索 `lactate`。选中一篇有原文的论文，点击「**就这篇提问**」，在草稿中补上问题并发送。
2. 打开回答中的引用查看上下文。也可以点击「查看完整记录」，找到对应引句，选择「**核对这条引句的原文**」。
3. 点击「**加入证据夹**」，在对比矩阵中检查指标、对照和缺失项，再导出 Markdown 或 Word 报告。

### 核对引用来源

回答中的 `[E1]` 指向知识库证据，例如一条实验记录或一段论文原文。`[M1]` 则指向你上传的材料，例如 PDF 论文、Word 文档或 Excel 表格。

如果页面提示「按表格编号找到原文候选」，说明系统找到了表号，尚未匹配到引句。引用数值前，请核对表格的行、列和单位。即使找到了原句，仍需判断它支持哪些字段。详见[证据与原文定位](docs/EVIDENCE.md)。

### 比较三种检索模式

在「检索对照」中提交同一个问题，便可并排查看「不查知识库」「只用文本检索」「文本加图谱」三组回答、引用和模型核验结果。对照会消耗站点模型额度，批量结果可导出为 CSV。

## 离线试用

在仓库根目录用 Bash 和 Python 3.11 试用[引句定位](metabolic-agent/backend/app/library/quote_location.py)。示例只用标准库和演示数据。

```bash
PYTHONPATH=metabolic-agent/backend python - <<'PY'
from app.library.quote_location import locate_quote

source = r"The lactate concentration was $6.2 \pm 0.23$ mM."
quote = "The lactate concentration was 6.2 ± 0.23 mM."

match = locate_quote(source, quote)
print(match["method"])
print(source[match["start"]:match["end"]])
print(locate_quote(source, quote.replace("6.2", "9.2")))
PY
```

```text
format_normalized_quote
The lactate concentration was $6.2 \pm 0.23$ mM.
None
```

定位器识别出 `\pm` 和 `±` 的排版差异，返回原文中的字符位置。把 `6.2` 换成 `9.2` 后，同一句话就匹配不上了。更多示例见[引句定位测试](tests/test_library_evidence.py)。

## 部署与开发

| 模块 | 从这里开始 |
| --- | --- |
| Linux | 参考 [Linux 启动指南](docs/SERVER.md)准备 Python 3.11、PostgreSQL 和 pgvector。 |
| 模型 | [配置模板](configs/server.env.example)默认启用模拟模式。接入模型服务后，管理员可[切换站点默认模型](ARCHITECTURE.md#站点默认模型)。 |
| 数据 | 连接[只读知识服务](docs/KNOWLEDGE_API.md)，或用已有数据构建[全量索引](docs/FULL_LIBRARY.md)和[引句汇总](docs/EVIDENCE.md)。 |
| 版本 | 每轮问答固定一个知识版本。更新后仍可回看引用和收藏快照。详见[版本发布与回退](docs/KNOWLEDGE_RELEASES.md)。 |
| 部署 | [部署指南](docs/DEPLOYMENT.md)包含 Nginx 和 systemd 模板。请勿提交私有配置或密钥。 |

在独立的 Python 3.11 环境中运行与 [CI](.github/workflows/ci.yml) 相同的离线测试。

```bash
python -m pip install -r requirements-server.txt
python scripts/run_unit_tests.py --output outputs/ci/unit.json
```

代码导航 · [Agent 工具](metabolic-agent/backend/app/agent/tools.py) · [知识库查询](metabolic-agent/backend/app/library/) · [证据报告](metabolic-agent/backend/app/routers/evidence.py) · [前端组件](metabolic-agent/frontend/library/) · [前端构建说明](ARCHITECTURE.md#full-library)
