# Browser HTTP Compatibility

公网 HTTP 不提供 crypto.randomUUID 和异步 Clipboard API。localhost 与 HTTPS 能提供这些能力，因此只验收 API 或 localhost 无法覆盖公网浏览器发送消息。

`metabolic-agent/frontend/compat/browser-compat.js` 在主模块之前加载。它仅在原生 randomUUID 缺失时，使用 crypto.getRandomValues 生成 UUID v4，不使用 Math.random。复制操作优先调用原生 Clipboard API；失败或缺失时尝试用户点击触发的 selection-based copy。自动复制失败时显示只读文本对话框，不报告“已复制”。复制内容通过 textarea.value 传递，不插入 HTML。

目前前端交付仅包含 dist。`scripts/build_frontend_compat.py` 对两处已知复制事件执行精确替换，并生成版本化 JS 模块引用图，避免缓存与重复模块实例。所有原 JS 文件保留；兼容脚本和新模块使用新 URL。首页继续由后端以 Cache-Control:no-cache 提供。新域名启用 HTTPS 后会优先使用原生 API，无需修改兼容脚本或写死域名。

构建命令：在包含本次原始 dist 的源码副本中执行 `python scripts/build_frontend_compat.py --manifest <任务输出路径>`。构建会拒绝未知复制事件、已存在的版本化文件和重复生成，不覆盖旧发布物。

验收入口：`tests/browser_http_uuid.py`。浏览器验收需要既有 Playwright 开发环境及浏览器，通过参数提供 URL、浏览器路径和私有账号文件，不属于服务器运行依赖。候选使用独立数据库、模拟模型和非 localhost HTTP 主机名。公网验收使用独立低权限账号与一次有界真实问答，完成后停用账号并撤销部署访问。

发布仅新增带版本的资源并原子替换 index.html，不重启后端或改数据库。/api/health 中 build.source_sha256 是进程启动快照，本次静态文件热更新后不会立即变化；应以发布 manifest、磁盘文件及实际 HTTP 内容哈希核验这次前端版本。下次常规重启才会更新启动快照。

回退只需将任务备份的 index.before.html 原子恢复到 dist/index.html。新资源保留，无需删除文件或回滚业务数据。已打开的旧页面需刷新才能加载新发布。
