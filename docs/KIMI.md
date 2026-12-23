# Kimi Coding Plan

## Current Configuration

本机已使用用户提供的 Coding Plan Allegretto 密钥接入 Kimi。默认模型和核验模型为 `kimi-for-coding`，接口格式为 `anthropic`，Base URL 为 `https://api.kimi.com/coding/v1`。项目为该 Base URL 构造 `/messages`，完整地址为 `https://api.kimi.com/coding/v1/messages`，不会重复拼接版本路径。

官网同时提供 OpenAI 与 Anthropic 兼容协议。项目的 Harness 运行器使用 Anthropic 事件格式，因此采用原生 Messages 通道，保留工具调用、工具结果和 thinking 内容，不经 OpenAI 事件转换。模型标识与套餐权限以 [官方模型配置](https://www.kimi.com/code/docs/kimi-code/models.html) 和控制台实际结果为准。

`LLM_MOCK=false`，单次输出上限 8192，思考强度 low，问答运行上限 300 秒。后台新增了可选的“Kimi Coding Plan”全站模型，并将它设为默认。接入没有安装或升级依赖。

## Credentials

密钥通过隐藏终端输入保存到忽略的 `configs/server.env`，字段为 `LLM_API_KEY`，文件权限为 0600；没有写入源码、示例、文档或命令行参数。`LLM_BASE_URL` 是通用地址配置。未设置通用字段时仍兼容旧的 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_BASE_URL`。

后台保存的模型服务字段优先于环境配置。本次清除了该行的旧密钥覆盖，使用私有环境文件中的新密钥；模型登记行本身不另存密钥。真实凭据留在后端，运行器只取得本次运行的内部网关令牌，通用 LLM、Kimi、Moonshot 和旧 DeepSeek 密钥都从子进程环境移除。

以后可在项目专用环境运行 `python scripts/set_llm_key.py` 通过隐藏提示保存新密钥。保存后需重新加载本应用，密钥不会由脚本打印。后台也可保存密钥，但后台值会覆盖私有文件中的值。不要在聊天或 Git 中粘贴密钥。

## Code and Configuration

`app/agent/endpoints.py` 统一模型 API 地址。`app/agent/llm.py` 在缺少密钥时先失败，不发出问题内容；上游回显完整密钥时予以遮蔽。模型列表遇到认证、权限或限流错误立即返回，不尝试绕过。客户端标识为真实的 `metabolic-agent/0.1`，没有冒用其他编程工具身份。

`scripts/configure_kimi.py` 核对应用没有活跃运行，备份私有配置和相关 settings 行，再配置站点服务、模型、上限及订阅计价。它不发模型请求，也不自动重启。示例字段在 `configs/kimi-coding.env.example`，应合入已有私有配置。知识库、Neo4j 和原有用户记录均保留。

连接测试接口在模拟模式返回 `ok:false, mock:true`，不会再把模拟结果显示为真实连接成功。切换前的配置和模型 settings 保存在忽略的 `outputs/server/backups/kimi-*/`，目录权限为 0700，敏感备份为 0600。

## Quota and Accounting

Coding Plan 使用会员额度，不能套用原 DeepSeek 的人民币单价。本次将站点的输入、缓存与输出人民币估算单价设为零；问答继续记录供应商返回的真实 token。界面上的 ¥0 表示没有配置按量人民币估算，不表示套餐不消耗额度，也不表示免费。

旧 7 次模拟运行及其约 ¥0.15 的内部估算保留原样，没有把旧记录改成真实调用。套餐剩余额度和是否产生额外使用费用以 Kimi 控制台为准；本项目没有接入套餐余额接口。官方说明：[平台与套餐区别](https://www.kimi.com/code/docs/en/kimi-code/faq.html)。

## Validation

72 项单元/契约测试通过，覆盖版本路径、真实凭据隔离、缺钥先失败、原生工具与思考内容透传、错误脱敏、权限/额度失败停止、模拟连接不冒充成功和订阅金额估算。

真实模型发现接口返回 6 个模型标识。短连接使用实际 Kimi API，收到“正常”，供应商报告输入 39、输出 11 token。

使用原问题“酿酒酵母生产对香豆酸，已有水平、改造策略、起始菌株与路线”完成一次真实 Harness/MCP 问答。运行 ID 为 `8ac7dda57a5a41acba3ac0cea6a5c1ad`，会话 ID 为 `8be2e0601ca6469aa023d36daf07b9c9`。耗时 65.7 秒，模型网关调用 7 次，工具步骤 11 次，包括本地检索和 Neo4j 原记录回读；保存 22 条证据引用。真实输入 79041、输出 3053 token，输入中缓存命中 57163 token。缓存命中是输入的子集，不额外累加。

浏览器已确认界面显示 Kimi Coding Plan 和综合回答；检索得到的证据可点开回读。当前精选库仍为 24 篇、66 条记录，Neo4j 仍固定原实体与科学版本。结果工件保存在 `/data/m252712062/working_dir/metabolic_agent_kimi_coding_20261206/outputs/`，其中 `answer.md` 是未人工改写的真实答复。

## Scientific Scope

本次通过的是模型服务、工具、来源引用和综合输出链路。它不构成科研结论的独立验收。试答中“最高产”“普遍不高”等概括仍超出有限检索可支持的范围；缺失绝对滴度的记录不能用于最高产量排序，跨宿主数据也不能替代酿酒酵母的结论。原答复和追溯信息保留，后续应另做事实准确率与检索覆盖评估。

官方将 Coding Plan 权益面向编程 Agent；产品与团队集成另有开放平台。此次使用真实客户端标识验证，没有改写身份标识来绕过权限或额度限制。配置能连通不改变套餐适用范围。

## Operation

刷新页面后，新建会话并选择“Kimi Coding Plan”。旧模拟会话不会自动改写；建议用新会话开始，避免旧模拟检索上下文影响模型。

重启使用 `bash scripts/server.sh stop`，确认会话退出后执行 `bash scripts/server.sh start`。健康接口 `/api/health` 应显示 `mock:false`。没有活跃运行时再切换模型服务。若要恢复之前配置，需要同时恢复备份的私有环境文件及 settings 中的 provider/model/prices/limits；不要将备份中的密钥打印或提交。

本次没有自动 Git 提交或推送。
