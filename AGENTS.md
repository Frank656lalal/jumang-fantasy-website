# 工程与 Agent 协作规范

本仓库托管 JFFL 静态站（`preview-fusion/`）及其 ESPN / NFLverse 数据同步链路。所有协作者与编码 Agent 在本仓库开发时均须遵守以下规范：

## 1. 跨平台优先（严禁平台与本机路径硬编码）
- **严禁在源码或脚本中硬编码个人或操作系统专属绝对路径**（例如 Windows 盘符 `C:\` / `D:\`、个人工作目录或固定的浏览器安装路径）。
- 项目内路径必须基于仓库根目录、`__file__` 或 `__dirname` 相对解析，并支持通过命令行参数（`--root`、`--out`）或环境变量（`CHROME_PATH` 等）覆盖。
- 可执行文件探测（如 Chrome / Chromium / Edge、Python）必须同时兼容 Linux、macOS 与 Windows，确保链路无需改代码即可在本机开发、Linux 服务器、容器或 CI 中运行。

## 2. 凭据与安全隔离
- 敏感凭据（`ESPN_SWID`、`ESPN_S2`）**只能**从进程环境变量（最高优先级）或仓库根目录被 `.gitignore` 排除的 `.env` 文件读取。
- **严禁**打印、记录日志、落盘写入 `preview-fusion/` 数据/JS/HTML/PNG/部署包，或将真实凭据与 `.env` 提交至 Git。

## 3. 显式依赖管理
- Python 运行时依赖统一声明在根目录 `requirements.txt`（开发检查工具 `ruff`、`pyright` 声明在 `pyproject.toml` 的 `[project.optional-dependencies].dev`），Node 依赖统一声明在根目录 `package.json` 与 `package-lock.json`。
- 核心构建与数据脚本不得依赖未在清单中声明的全局包（全局 `node_modules` 或系统全局 Python 包）。

## 4. 链路契约与提交前校验
- 保持 `fetch_espn_auto.py`、`build_league_from_raw.py`、`odds_model.py`、`pbp_refresh.py`、`release_check.py`、`preview-fusion/build-long.cjs` 等入口脚本的 CLI 参数、退出码及 `SYNC_RESULT` / `RELEASE_RESULT` JSON 输出结构稳定兼容。
- 保持所有数据质量守卫完整（`release_check.py` / `build_league_from_raw.py` 中的对账校验、`preview-fusion/build-long.cjs` 中的 `jumpEvents` 守卫）。
- 修改 Python 或 Node 代码后，提交前必须通过离线质量与静态检查门禁（可直接执行 `npm run check:all`）：
  - Python：`.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`、`.venv/bin/pyright`、`py_compile`
  - JS：`npm run lint:js`（ESLint）、`npm run format:js:check`（Prettier）、`npm run typecheck:js`（`tsc -p jsconfig.json --noEmit`）
  - 链路门禁：`release_check.py --self-test`、`node preview-fusion/build-long.cjs --root=. --dry-run`
  - 以及仓库内已接入的单元测试 / 回归测试套件。
