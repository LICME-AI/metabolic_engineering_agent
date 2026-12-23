# Runtime Baseline Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task. No parallel agents or shared writable checkouts are needed.

**Goal:** 将临时服务器实际运行代码及必要修复交付到现有私有仓库。

**Architecture:** 保留已运行模块，在独立分支上导入代码快照。新增小模块处理结果文件和模型目的地策略；运行配置、数据和测试服务完全隔离。

**Tech Stack:** Python 3.11、FastAPI、PostgreSQL/pgvector、原生 Harness、unittest、HTTP smoke。

**Spec:** docs/superpowers/specs/2026-12-08-runtime-baseline-design.md

## Global Constraints

Python 使用 opensyn。运行目录只读；不升级其环境、不修改其配置、不重启其服务。GitHub 私有权限保持不变。只提交代码、脱敏示例和文档，不提交凭据、数据库、业务材料或模型文件。

## Review Focus

- 输出目录自身及子文件链接、父级路径、文件大小限制；期望均不能导出工作区外字节。
- 普通用户通过新建、修改、测试、旧记录或站点回退选择目的地址；期望只能复用管理员批准的地址。
- 强制取消时组长存活或已退出；期望 Linux 后代任务均结束。
- 服务启动后磁盘发生改动；期望健康接口仍代表该次启动所固定的 revision。
- mock 与真实服务、样例与正式图谱；期望测试报告明确来源和边界。

### Task 1: Import Running Source

**Files:** 运行快照中的 137 个源文件；docs/RELEASE_BASELINE.md。

- [x] 通过运行进程、启动入口和健康接口确认运行目录。
- [x] 读取并验证源快照，排除运行资料，扫描凭据候选。
- [x] 在 codex/runtime-baseline-20261208 分支导入，保留服务器未提交功能。
- [x] 记录与源快照的差异及外部依赖。

### Task 2: Boundary Regressions

**Files:** tests/test_release_boundaries.py；agent/result_files.py；agent/model_policy.py；agent/manager.py；agent/sandbox.py；routers/models.py。

- [x] 加入导出链接、可信模型地址及进程组用例，确认旧代码失败。
- [x] 统一结果读取边界，普通用户模型地址复用管理员配置，建立 Linux 进程组。
- [x] 回归上述用例及原 106 项测试，解决实际失败；最终 124/124。

### Task 3: Release Identity And Migration Documentation

**Files:** backend/app/release.py；backend/app/main.py；README.md；ARCHITECTURE.md；CONTEXT.md；docs/RELEASE_BASELINE.md。

- [x] 固定启动 revision，并测试服务启动后返回值不漂移。
- [x] 更新运行来源、源码缺失、数据和外部依赖迁移说明。
- [x] 替换错误的“本轮未测试”笼统描述，保留带日期的历史边界。

### Task 4: Isolated Acceptance And Delivery

**Files:** tests/server_smoke.py；docs/RELEASE_BASELINE.md；任务输出报告。

- [x] 在独立 Linux 目录运行单元/契约测试；不加载生产配置或数据连接。
- [x] 使用独立数据和端口完成 HTTP smoke；短真实模型及 1 条真实 Agent 问答通过。
- [x] 检查差异、凭据、语法、Git 状态和快照一致性。
- [x] 提交并推送可追溯版本，核对远端提交与私有权限，交付测试及迁移限制；应用代码提交 ceae315，后续文档状态提交不改变已测源码摘要。
