# red-phoenix-packstudio

Red Phoenix 文物随型包装设计工具 **PackStudio**：正射照片/三维扫描取型，EPE 随型内衬分层出图，对接 `red-phoenix-relic-transport-ops`。

> 协作规则（WIP = 1、不擅自提交/推送、改范围先确认、统一使用毫米 `mm` 单位）详见 [AGENTS.md](./AGENTS.md)。

## 技术定版与锁定版本

所有直接依赖均已锁定精确版本并附带 lockfile（`package-lock.json`、`src-tauri/Cargo.lock`、`sidecar/uv.lock`），不引入方案外框架。

### 工具链（已验证环境）

| 组件 | 锁定 / 验证版本 | 说明 |
| --- | --- | --- |
| macOS | Apple Silicon (arm64) | 桌面端目标平台 |
| Node.js / npm | `26.14.0` / `11.21.3` | 前端构建与 Tauri CLI |
| Rust (`rustc` / `cargo`) | `1.100.1`（MSRV `1.92`） | Tauri 2 桌面壳与 SQLite |
| Python | `3.13.17`（由 `sidecar/.python-version` 锁定） | 几何计算侧车运行时 |
| uv | `0.13.12` | Python 侧车环境与锁文件管理 |

### 前端依赖（`package.json` + `package-lock.json`）

| 包名 | 锁定版本 | 用途 |
| --- | --- | --- |
| `vue` | `3.5.47` | Vue 3 桌面界面 |
| `@tauri-apps/api` | `2.13.0` | 前端调用 Tauri Rust 命令 |
| `@tauri-apps/cli` | `2.13.0` | Tauri 2 开发与打包 CLI |
| `typescript` | `6.0.3` | TypeScript 类型系统 |
| `vue-tsc` | `3.4.1` | Vue SFC 类型检查 |
| `vite` | `8.4.2` | 前端开发服务器与打包 |
| `@vitejs/plugin-vue` | `6.1.1` | Vite Vue 3 插件 |

### Rust / Tauri 2 / SQLite 依赖（`src-tauri/Cargo.toml` + `src-tauri/Cargo.lock`）

| Crate | 锁定版本 | 用途 |
| --- | --- | --- |
| `tauri` | `2.13.0` | Tauri 2 桌面主进程 |
| `tauri-build` | `2.8.0` | Tauri 2 构建脚本 |
| `serde` | `1.0.230` | 进程间数据结构序列化 |
| `serde_json` | `1.0.157` | JSON-RPC 侧车通信 |
| `rusqlite`（`bundled`） | `0.43.0`（内置 SQLite `3.54.1` / `libsqlite3-sys` `0.40.0`） | 本地 SQLite 数据库与迁移 |

### Python 几何计算侧车（`sidecar/pyproject.toml` + `sidecar/uv.lock`）

| 组件 | 锁定版本 | 用途 |
| --- | --- | --- |
| `packstudio-sidecar` | `0.1.0` | 侧车服务本体（当前切片仅依赖 Python 标准库，无第三方框架） |
| `hatchling`（build-system） | `1.29.0` | Python 包构建后端 |

## 目录结构

```text
red-phoenix-packstudio/
├── AGENTS.md                         # Agent / 协作者工作约定（WIP=1、不提交、单位 mm）
├── README.md                         # 项目说明、锁定版本、目录结构与本地启动指南
├── index.html                        # Vite 入口页面（标题 PackStudio）
├── package.json                      # 前端精确锁定依赖与 npm scripts
├── package-lock.json                 # npm 锁文件
├── tsconfig.json                     # 前端 TypeScript 配置
├── tsconfig.node.json                # Vite 配置文件 TypeScript 配置
├── vite.config.ts                    # Vite 开发端口（1420）与构建配置
├── src/                              # Vue 3 + TypeScript 桌面界面
│   ├── main.ts                       # 应用挂载入口
│   ├── App.vue                       # 主界面：任务 / 取型 / 材料库三占位页签 + 侧车版本展示
│   ├── style.css                     # 基础样式（无第三方 CSS 框架）
│   ├── env.d.ts                      # Vite 类型声明
│   └── lib/
│       └── tauri.ts                  # Tauri 命令调用封装（侧车版本、数据库状态）
├── src-tauri/                        # Tauri 2 Rust 桌面壳
│   ├── Cargo.toml                    # Rust 精确锁定依赖
│   ├── Cargo.lock                    # Cargo 锁文件
│   ├── build.rs                      # Tauri 构建入口
│   ├── tauri.conf.json               # 窗口标题 PackStudio 与构建配置
│   ├── capabilities/
│   │   └── default.json              # Tauri 2 默认窗口权限
│   ├── icons/                        # 应用图标（含 macOS .icns）
│   ├── migrations/
│   │   └── 0001_init.sql             # 初始空迁移（当前切片不建业务表）
│   └── src/
│       ├── main.rs                   # 桌面可执行文件入口
│       ├── lib.rs                    # Tauri 初始化、命令注册与退出清理
│       ├── db.rs                     # SQLite 建库、顺序事务迁移机制与单元测试
│       └── sidecar.rs                # Python 侧车进程生命周期管理与 stdio JSON-RPC
└── sidecar/                          # Python 几何计算侧车进程
    ├── .python-version               # 锁定 Python 3.13.17
    ├── pyproject.toml                # Python 侧车配置与精确依赖声明
    ├── uv.lock                       # uv 锁文件
    ├── packstudio_sidecar/
    │   ├── __init__.py               # 服务名与版本号（0.1.0）
    │   ├── __main__.py               # `python -m packstudio_sidecar` 入口
    │   └── server.py                 # stdio JSON-Lines 空服务（version / ping / shutdown）
    └── tests/
        └── test_server.py            # 侧车标准库单元测试
```

## 本地启动（macOS）

### 前置依赖

确保本机已安装：
- Xcode Command Line Tools（`xcode-select --install`）
- Node.js / npm
- Rust 工具链（如未加载环境变量，先执行 `source "$HOME/.cargo/env"`）
- `uv`（用于同步 Python 侧车虚拟环境）

### 1. 安装前端与 Python 侧车依赖

```bash
npm ci
(cd sidecar && uv sync --frozen)
```

### 2. 启动 PackStudio 桌面应用

```bash
source "$HOME/.cargo/env"
npm run tauri dev
```

启动后将打开标题为 **PackStudio** 的 macOS 桌面窗口：
- 顶部显示三个占位页签：**任务**、**取型**、**材料库**，点击可切换并查看各自空状态提示。
- 顶部右侧与底部状态栏自动调用 Python 侧车并显示版本号（例如 `Python 侧车 v0.1.0 (Python 3.13.17)`），点击 **检测侧车** 可再次实时调用验证双进程通路。
- 启动时自动在 macOS 应用数据目录创建空 SQLite 数据库并执行迁移（默认路径：`~/Library/Application Support/com.redphoenix.packstudio/packstudio.db`，底部状态栏显示 SQLite 版本与当前迁移版本 `v1`）。

> 可选环境变量覆盖：
> - `PACKSTUDIO_SIDECAR_PYTHON`：指定 Python 解释器路径（默认自动使用 `sidecar/.venv/bin/python`）
> - `PACKSTUDIO_DB_PATH`：指定本地 SQLite 数据库文件路径

## 验证与自检命令

```bash
# 前端 TypeScript 检查与构建
npm run build

# Rust SQLite 迁移 + Rust↔Python 侧车双进程通信单元测试
source "$HOME/.cargo/env"
cargo test --manifest-path src-tauri/Cargo.toml

# Python 侧车单元测试
(cd sidecar && .venv/bin/python -m unittest discover -s tests -v)
```
