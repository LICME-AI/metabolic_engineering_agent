<p align="center">
  <a href="https://www.metabolicagent.com.cn/">
    <img src="docs/assets/metabolic-agent.svg" width="68" height="68" alt="Metabolic Agent">
  </a>
</p>

<h1 align="center">Metabolic Agent</h1>

<p align="center">
  <strong>知识图谱引导的代谢工程科研智能体</strong><br>
  <sub>Knowledge Graph-Guided AI Agent for Metabolic Engineering</sub>
</p>

<p align="center">
  <strong><a href="https://www.metabolicagent.com.cn/">Website ↗</a></strong>
  &nbsp;·&nbsp;
  <a href="#documentation">Documentation</a>
  &nbsp;·&nbsp;
  <a href="#quick-start">Quick Start</a>
</p>

<p align="center">
  <a href="https://www.metabolicagent.com.cn/">
    <img src="docs/assets/hero-banner.jpg" width="100%" alt="打开 Metabolic Agent 在线工作台">
  </a>
</p>

## Overview

Metabolic Agent 帮助研究者查找代谢工程文献、比较实验结果并评估候选策略。它根据研究问题规划检索，结合知识图谱和论文原文整理不同研究的宿主、实验条件与对照。研究者可以从回答中的引用回到原文，逐项核对证据。

[知识库基准版本](docs/FULL_LIBRARY.md)收录 **46,174 篇论文**，其中 **43,178&nbsp;篇**可查阅原文。系统从中自动提取了 **816,767&nbsp;条**实验记录。

<p align="center">
  <img src="docs/assets/research-map.png" width="100%"
       alt="研究路线图。评估知识图谱能否改善候选策略设计，并在两个拟验证场景中检验预期效果。">
</p>

## Key Features

在[问答模式](docs/AGENT_GUIDE.md#working-modes)中查阅论文、核对引用，或切换到任务模式，分析上传的数据并生成图表。

<p align="center">
  <img src="docs/assets/agent-capabilities.svg" width="100%"
       alt="六项能力涵盖任务规划与记忆、候选策略分析、图谱检索、引用核对、数据分析和跨研究比较。">
</p>

## Quick Start

打开 **[Metabolic Agent 在线工作台](https://www.metabolicagent.com.cn/)** 并登录。
在「全量知识库」检索 `lactate`，选择一篇可查阅原文的论文，点击「就这篇提问」。

> 文中报告的乳酸浓度是多少？请给出原句，保留单位和误差项。能判断这是作者实测的结果吗？

**回答示例** · 以下使用[离线示例](docs/AGENT_GUIDE.md#offline-example)中的模拟数据。

> 乳酸浓度为 **6.2 ± 0.23 mM** `[E1]`。
>
> “The lactate concentration was 6.2 ± 0.23 mM.”
>
> 这句话没有说明数据来源。判断是否为作者实测，还需核对上下文中的实验描述和引文。

点击回答中的 `[E1]` 查看出处。要比较多篇论文，可将记录加入「证据夹」，并排核对指标、单位与对照。

## Installation

在 Linux 上激活 Python 3.11 环境后，从仓库根目录安装依赖并首次生成配置。

```bash
python -m pip install \
  -r requirements-server.txt
python scripts/serve.py --prepare
```

仓库不含论文原文、数据库和索引。
请按 [Linux 启动指南](docs/SERVER.md)配置本地数据，或接入已有的[只读知识服务](docs/KNOWLEDGE_API.md)。

## Roadmap

- **系统评估** · 比较三种检索模式，看哪些证据能支持智能体提出的候选策略。
- **实验验证** · 计划在裂殖壶菌油脂和大肠杆菌番茄红素两个场景中检验候选策略。
- **工具扩展** · 探索多智能体协作与基因组尺度代谢模型的接入。

## Documentation

| 主题 | 文档 |
| --- | --- |
| 使用指南 | [取证流程] · [检索对照] |
| 知识库 | [术语检索] · [原文定位] · [知识图谱] |
| 工具 | [MCP 工具] · [科研技能] |
| 系统架构 | [架构图] · [设计说明] |
| 开发部署 | [部署指南] · [离线测试] |

[取证流程]: docs/AGENT_GUIDE.md
[检索对照]: docs/AGENT_GUIDE.md#retrieval-comparison
[术语检索]: docs/scientific-search.md
[原文定位]: docs/EVIDENCE.md
[知识图谱]: docs/NEO4J.md
[MCP 工具]: docs/AGENT_GUIDE.md#mcp-tools
[科研技能]: docs/AGENT_GUIDE.md#skills
[架构图]: docs/AGENT_GUIDE.md#architecture
[设计说明]: ARCHITECTURE.md
[部署指南]: docs/DEPLOYMENT.md
[离线测试]: docs/AGENT_GUIDE.md#development
