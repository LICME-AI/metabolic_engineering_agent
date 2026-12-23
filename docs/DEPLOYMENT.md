# Deployment Configuration

本仓库保存代码、无秘密配置模板和验证入口。真实server.env、数据库、上传文件、管理员凭据、服务token、SSH密钥、日志与备份独立保存。GitHub分支或PR不会自动更新在线服务。

## 网站备案页脚

在站点自己的应用配置 `server.env` 设置 `SITE_ICP_NUMBER`，随应用重启生效。请从备案平台复制当前域名对应的正式网站服务号，原样保留序号，不自行追加。域名或主体变化时重新核对。格式校验不能证明备案归属。配置为空时不显示页脚。

应用在返回的 HTML 中直接展示备案链接。上线后用未登录窗口核对首页和登录页，在桌面与手机检查聊天、知识库及底部导航，确认点击编号会在新标签页打开工信部备案管理系统。

## Render Without Applying

先从configs/deployment.env.example复制一份私有部署参数文件，填写目标机器的绝对路径、公开域名或IP、端口及资源策略。该文件不包含模型或数据库密钥，不可拿应用server.env代替；渲染器会拒绝未声明字段，也不展开进程环境变量。

```bash
python scripts/render_deployment.py \
  --config "$DEPLOYMENT_CONFIG" \
  --output-dir "$RENDERED_CONFIG_DIR"
```

输出metabolic-agent.nginx.conf和metabolic-agent.service，已有同名文件时拒绝覆盖。脚本不安装软件、创建系统账号、调用sudo、连接生产库或启用服务。应用的既有依赖中已包含python-dotenv，无新增运行依赖。

APP_ROOT、PYTHON_BIN、APP_CONFIG和NGINX_RUNTIME_DIR必须是Linux绝对路径；当前模板不接受路径中的空格或配置特殊字符。PUBLIC_SERVER_NAMES支持空格分隔的域名/IPv4，LISTEN_ADDRESS为IPv4/IPv6，HTTP_PORT显式指定。UPSTREAM_URL只接受明确的本机回环HTTP根地址，不将数据库或内部执行端口暴露为公开站点。

CPU_QUOTA、MEMORY_MAX、TASKS_MAX均必须明确填写。示例中的200%、2G、256只演示参数格式，不由脚本选择或应用。CPU_QUOTA=none会省略CPUQuota；内存和进程上限也可明确选择infinity。操作系统或父级cgroup仍可能有自己的限制。全站并发、单用户并发、每日额度、任务时长是应用参数，与这些服务资源字段不同。

## Reverse Proxy Behavior

HTTP模板的/api/auth/register、/api/docs与/api/openapi.json均转交应用，代理不额外关闭自助注册或文档，也不添加写死IP的Host拒绝规则。应用注册开关、验证、登录失败限制和账号额度仍由原应用负责。

/mcp与/gw为运行器内部回调，公开代理继续返回404；内部工具通过PUBLIC_BASE_URL连接后端。这个名称并不是浏览器的公开域名，当前内部回调应保留可达的本机地址。将它直接改成公开域名会使工具链经过公开拦截。

动态请求不缓存或缓冲；上传代理上限25MiB，应用当前上限20MiB。访问日志不记录查询参数、请求体或认证头。当前模板是已验收HTTP入口的通用化版本，不含域名证书、HTTPS、EdgeOne或数据库独立托管配置。

## Review And Activate Separately

操作者应核对路径、Nginx监听冲突、运行目录及worker权限，备份真实配置，并对目标机器上的完整配置执行nginx -t。通过后再有界reload。这里的模板测试不替代目标机器的原生Nginx检查；本次同步环境没有Nginx可执行文件。

systemd模板针对用户服务。安装或替换之前核对现有服务的配置、环境及运行状态；是否启用退出登录后持续运行、是否启用服务均属于独立部署操作。渲染文件并不完成这些动作。

未来使用HTTPS时，应分别配置浏览器到边缘、边缘到源站的证书和协议，并在验证后启用COOKIE_SECURE。证书验证路径、域名解析及跳转需要针对实际部署配置，不由此HTTP模板推断。

## Browser Acceptance

使用已安装Playwright的独立开发环境及现有浏览器，不在生产Conda环境临时安装测试依赖。通过参数提供浏览器路径、目标URL、专用验收账号文件和输出位置。

tests/browser_http_uuid.py要求非localhost HTTP入口，用专用测试账号发送一次有界问题，验证页面发送、回答渲染、复制粘贴、手动复制提示、UUID格式与HTTPS原生保留。默认问题不要求知识检索；真实模型调用需有预算。--knowledge验收固定知识回答时使用，不能把通过当成科研质量验收。

tests/browser_registration.py实际创建一个非管理员验收账号，验证自动登录、退出再登录、知识库读取、权限及公开代理路径，不发送模型问题。--base必须明确提供；账号文件包含测试username、password、display_name，脚本会补写id。当前原程序新账号额度0，默认按该值核验；数据计数可用--expected-papers与--expected-records明确约定。完成后由管理员停用该标记账号；不自动删除数据。

仅对独立的回环地址测试后端，可显式指定--direct-backend跳过公开代理特有的内部路径拦截检查；脚本会拒绝对非回环URL使用此选项。这不替代公开入口验收。

这两个脚本会在指定输出目录保留结果，须使用专用测试账号，不能用真实用户账号或复制生产会话进行验收。
