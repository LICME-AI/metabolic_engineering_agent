# Import Baseline

## Source

来源为用户导入的 `metabolic-agent-win64.zip`，大小为 264256315 bytes。

SHA-256: `4ac7544891f58d86f260d6992bf08a54aa0f4bd4e555cdca17d10fa2574d9ad7`。

原压缩包保留在项目根目录，并由 `.gitignore` 排除。

## Included Files

从压缩包逐字节提取 57 个应用文件，共 1218623 bytes：

- `metabolic-agent/backend/app/` 下的 Python 源码。
- `metabolic-agent/frontend/dist/` 下的前端构建文件。
- `metabolic-agent/runtime/launcher.py`。
- 三个 Windows `.bat` 脚本和原始 `README.txt`。

另行新增无真实密钥的 `config.env.example`。`windows-bundle-packages.txt` 来自原包的 Python distribution metadata，保留包名及版本，不构成依赖兼容性验证或安装授权。

## Excluded Files

原始 `config.env`、`runtime/python/` 及整个 `data/` 未提取到代码目录，不进入 Git 历史。它们仍保留在原始 ZIP 中，包含本地配置、Windows Python 与第三方运行环境、PostgreSQL 数据目录和知识库。

## Verification

所有提取的 Python 文件均通过 `opensyn` 环境中的 AST 语法解析。常见 API key、GitHub token、私钥和 URL 内嵌凭据模式检查未发现匹配；该检查不保证识别全部秘密。选中文件与 ZIP 内容保持一致。

全量暂存差异检查发现原始前端构建文件 `docx-preview-DmbEnXo_.js` 第 13 行有一处行尾空格，位于样式模板字符串中。本次保留原始构建文件，不手工改写第三方构建内容。其余源码和新增文档的差异格式检查不包含该前端构建目录，并将原包的 CRLF 视为合法行尾。

本次没有启动应用。原包没有前端可编辑源码、项目构建声明或测试套件，因此目前不能宣称仓库已支持完整重建或功能验收。
