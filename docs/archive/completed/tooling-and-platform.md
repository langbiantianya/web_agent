# 已完成：平台与工具链

> 本文件是 [docs/design/TODO.md](../../design/TODO.md) 里**已完成**条目的归档，
> 原「已完成」一节的两条（Python 3.14 统一锁定、Workflow 可视化编排）。

> 保留原文只为追溯，**不是当前待办**；当前口径见 [设计总目录](../../design/README.md)。

- [x] **P1：Python 版本统一锁定 3.14 与 pywin32 显式钉版**
  主服务、admin-web、studio、dispatcher、sandbox 与测试镜像统一锁定 Python 3.14，
  本地开发环境同步到 3.14.7（用带版本号的解释器路径重建，避免 scoop `current`
  软链把 venv 拽到别的版本、留下 ABI 错位的 `.pyd`）。升 3.15 的前置条件写进
  上一节的「Python 3.15 升级」。同时在 `requirements.txt` 显式钉住
  `pywin32==312; sys_platform == "win32"`——它是 MCP SDK 在 Windows 上的硬依赖
  （`mcp.server.stdio` → `mcp.os.win32.utilities` → `pywintypes`），此前只靠
  `mcp` 传递引入，轮子按 CPython ABI 发布，解释器一换就只剩旧 `.pyd`。
  venv 重建方式也写进了 `app/README.md`（必须用带版本号的解释器路径）。

- [x] **P1：Workflow 编排可视化**
  手写 definition JSON 的后台编辑器已替换为拖拽画布编排器
  （`/admin/workflows/{code}`），见 [V4.8](../../../app/design/v4.8-workflow-visual-editor.md)。
  图结构校验规则仍只有一份（`app/core/workflow_def.py`），后台通过
  `POST /admin/workflows/validate` 拿结构化问题，客户端 API 契约不变。
