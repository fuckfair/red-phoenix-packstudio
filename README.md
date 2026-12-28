# red-phoenix-packstudio

Red Phoenix 文物随型包装设计工具 **PackStudio**：正射照片 / 三视图 / 三维扫描取型，EPE 随型内衬分层出图，对接 `red-phoenix-relic-transport-ops`。

> 协作规则（WIP = 1、不擅自提交/推送、改范围先确认、统一使用毫米 `mm` 单位）详见 [AGENTS.md](./AGENTS.md)。
> 许可协议：本项目采用 [PolyForm Noncommercial License 1.0.0](./LICENSE) 协议发布，**仅限非商业用途使用，禁止商业使用**，详见文末「许可协议」。

## 当前版本（v1.3.0）

当前清单版本 **1.3.0**（`package.json`、`src-tauri/tauri.conf.json`、`src-tauri/Cargo.toml`、`sidecar/pyproject.toml`、`sidecar/packstudio_sidecar/__init__.py` 五处一致，`npm run check:versions` 校验）。当前版本是可安装的本地桌面工具，数据留在本机 SQLite 与照片目录。安装包由合并后人工打 `v1.3.0` tag 触发 CI 产出，仓库内不预打 tag。

当前版本包含：

1. 新建任务向导：支持「拍照三视图（4 阶段）」与「三维扫描（3 阶段）」两种取型方式；内置平面书画、低矮瓷器、瓶体、青铜大件、异形摆件五类预设，自动带出材料/板厚/间隙/设备/箱体余量，支持示例图或扫描模型快速导入并自动回填尺寸、草稿保存与续做，可生成作业单 PDF 与排版切割 DXF。
2. 包装任务全流程：草稿 / 设计中 / 待试装 / 已定稿 / 已装箱，版本锁定，未定版材料定稿拦截与强制留痕，`.rppack` 导入导出。
3. 取型页双模式工作台：顶部互斥切换「拍照取型 / 三维扫描」（任务级持久化，切换保留各自数据、已有分层时弹窗确认不静默覆盖）。
   - **拍照取型**：顶部三视图缩略卡（俯视 / 正面 / 侧面）+ 右侧独立「近似三维（仅核对）」区，支持照片导入、ArUco 标定与手动两点兜底、轮廓、外扩、样条节点修正、高度剖面自动分配每层缩放、分层内衬、支撑块与单任务整板排版；视觉外壳近似 3D 预览（复用统一 `Overall3DPreview` 组件，支持爆炸视图与按层隔离）与导出明确标注「近似模型 / 非测量级」，不作为切割依据。
   - **三维扫描三步流程（导入模型 → 摆正 → 生成分层）**：支持导入 Revo Scan 等导出的 STL / OBJ / 网格 PLY（点云 PLY 提示先建网），导入前单位校验并需人工确认换算倍率、包围盒尺寸与任务尺寸逐向核对（超 5 mm 标黄）、覆盖或另存新版本、合成演示瓶体 STL（120×120×240 mm）；支持非破坏式 **网格修复**（基于 `trimesh + networkx` 与纯 NumPy Liepa 2003 最小面积 DP 补洞）：拓扑体检、重复/退化面清理、精确表面距离去浮空碎片并保护分体器物（如盖/座）、法线统一、姿态感知器口保护（已摆正按姿态坐标系并豁免底面转盘孔直径比上限；未摆正直径比阈值与已摆正对齐为 `30%` 并结合近口沿/颈部 flare 保守保护疑似器口）、补洞后验校验回滚、选项变更自动作废旧预览，预览确认后以新版本记录落库并保留血缘可撤销；原始模型文件永不改写，摆正姿态以 XYZ 旋转角度保存到数据库（Z 轴为高，mm），提供自动摆正建议（PCA 主轴分析 + 底面平面拟合，仅预览、确认后保存并回填任务尺寸；矮宽器物降低置信度提示人工确认）、三点定底面（仰视选点、最近表面吸附、悬停预高亮与拖拽防误触，选满 3 点预览确认扶正）、手动 XYZ 角度输入与 ±90° 翻转微调及一键重置；支持沿 Z 轴逐层区间采样切片取最大外轮廓并集并外扩（默认间隙 `5 mm`），并提供统一双模式 **总体 3D 预览**（真实扫描模型叠加各层 EPE 内衬、爆炸视图滑杆、按层隔离、2D/3D 联动，高密网格启用体素聚类抽稀预览并在极端回退均匀抽稀时显式提示告警），直接打通既有整板排版、多任务拼板、成本计算、作业单 PDF 与分层/排版 DXF 导出；设置页可指定导出目录开启文件夹监听，发现新模型后弹窗导入当前/已有任务或新建任务。
4. 材料库与设备库：材料在用 / 未定版 / 停用；设备涵盖振动刀、数控铣（仅建档）、激光（EPE 安全警告）、外协以及三维扫描仪档案（预置 POP 4、POP 3 Plus、创想 Otter、创想 Raptor、先临 EinScan，支持自定义）。
5. 箱体 / 囊匣尺寸（GB/T 23862）、包装单元标签 PDF、作业单 PDF、外协包 ZIP、DXF；多任务拼板批次、余料、耗材面积与材料费分摊、月度材料费报表。
6. 外箱规格与外箱装载单（支持 2D 分层俯视图与 Three.js 3D 立体视图切换、按层隔离与重心显示）、装载作业单 PDF。
7. 一键备份、恢复前自动留底、每日自动备份（保留 7 份，可指向 NAS）、先备份后清旧与恢复出厂标准数据。
8. 内置标准默认档案（无酸 EPE/EVA/酸性禁用示例、振动刀/数控铣/激光/外协与三维扫描仪设备、木箱小中大与航空箱、背景垫标定预设）；设置页全流程演示数据一键导入/清除，共 **5 类完整演示案例**（平面书画草稿、低矮瓷器待试装、三视图瓶体设计中、异形摆件已定稿、大件青铜鼎已装箱），覆盖三视图/近似 3D、试装与失败修正留痕、余料、拼板批次、外箱装载单与双月成本报表；应用内「使用流程」操作引导页接入五类案例与三维扫描路线。
9. 品牌 Logo 与 UI 体系：矢量火凤徽标与字标、品牌配色与设计令牌、全站界面/启动页/应用图标/favicon 统一，作业单与包装单元标签 PDF 同步嵌入矢量 Logo；六张主数据表宽屏固定列宽防挤压并支持窄屏横向滚动。

当前版本明确不做、仍保持现状或待验证项：

- **异形摆件真实链（修复 → 摆正 → 生成分层 → 排版 → 作业单）尚未完整验收**（当前自动化回归基于合成/测试模型，不得视为已完成真实异形摆件全链验收）。
- **macOS 未签名 / 未公证**（尚未配置 Apple 组织账号开发者证书与公证凭据，首次打开需按 Gatekeeper 放行指引操作，详见 [docs/release-v1.3.0.md](docs/release-v1.3.0.md)）。
- 材料目录未完成现场定版（内置 `EPE-DEFAULT` 仍为未定版；定稿默认拦截）。
- 扫描仪未直接接入应用；模型仍通过 Revo Scan 等扫描软件导出文件或监听导出目录进入（网格修复目前聚焦保守拓扑修复与闭合洞补洞，不包含全局去噪、重建/重网格）。
- 服务端 / 账号 / 远程同步未接入（updater 仅预留配置位）。

发版说明见 [docs/release-v1.3.0.md](docs/release-v1.3.0.md)（历史版本 [v1.2.0](docs/release-v1.2.0.md)、[v1.1.0](docs/release-v1.1.0.md)、[v1.0.0](docs/release-v1.0.0.md)），全流程勾选清单见 [docs/acceptance-v1.md](docs/acceptance-v1.md)。

## 技术定版与锁定版本

所有直接依赖均已锁定精确版本并附带 lockfile（`package-lock.json`、`src-tauri/Cargo.lock`、`sidecar/uv.lock`），不引入方案外框架。

### 工具链（已验证环境）

| 组件 | 锁定 / 验证版本 | 说明 |
| --- | --- | --- |
| macOS | Apple Silicon (arm64) | 桌面端目标平台 |
| Node.js / npm | `26.14.0` / `11.21.3` | 前端构建与 Tauri CLI |
| Rust (`rustc` / `cargo`) | `1.100.1`（MSRV `1.94`） | Tauri 2 桌面壳与 SQLite |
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
| `three` | `0.187.0` | 外箱装载三维立体交互视图（WebGL 不可用时自动回退 2D 俯视图） |
| `@types/three` | `0.187.0` | Three.js TypeScript 类型定义 |
| `@playwright/test` | `1.66.0` | 前端端到端冒烟测试与 CI 回归 |

### Rust / Tauri 2 / SQLite 依赖（`src-tauri/Cargo.toml` + `src-tauri/Cargo.lock`）

| Crate | 锁定版本 | 用途 |
| --- | --- | --- |
| `tauri` | `2.13.0` | Tauri 2 桌面主进程 |
| `tauri-plugin-dialog` | `2.9.0` | 原生系统文件保存对话框（DXF 导出选路径） |
| `tauri-build` | `2.8.0` | Tauri 2 构建脚本 |
| `serde` | `1.0.230` | 进程间数据结构序列化 |
| `serde_json` | `1.0.157` | JSON-RPC 侧车通信 |
| `rusqlite`（`bundled`） | `0.43.0`（内置 SQLite `3.54.1` / `libsqlite3-sys` `0.40.0`） | 本地 SQLite 数据库与迁移 |

### Python 几何计算侧车（`sidecar/pyproject.toml` + `sidecar/uv.lock`）

| 组件 | 锁定版本 | 用途 |
| --- | --- | --- |
| `packstudio-sidecar` | `1.3.0` | 侧车服务本体（ArUco 标定板 PDF、自动透视校正、拍摄质量检查、OpenCV 分割、外扩、样条拟合、三视图剖面与近似 3D、三维扫描模型解析/单位校验/体素聚类抽稀预览/网格修复/非破坏式摆正/Z 轴分层切片、分层、整板/多任务排版、箱体装载、品牌 Logo 与矢量 PDF、作业单/标签 PDF、外协包 ZIP 与 DXF 导出） |
| `ezdxf` | `1.4.5` | R2010 DXF 毫米图纸生成（`CUT` 闭合多段线 / `MARK` 标记 / `DIM` 尺寸标注） |
| `opencv-python-headless` | `5.1.0.95` | 图像读取、ArUco 标记生成与检测（`cv2.aruco`）、透视校正、阈值分割、轮廓提取与距离变换 |
| `numpy` | `2.5.5` | 毫米坐标几何计算、精确有符号距离场、样条拟合、边界环补洞与误差验证 |
| `trimesh` | `5.2.6` | 三维扫描网格拓扑清理、连通分量拆分与绕序修复（MIT 协议，纯 Python 零动态库） |
| `networkx` | `3.7` | 网格连通分量图分析与绕序一致性支持（BSD-3-Clause 协议，纯 Python 零动态库） |
| `hatchling`（build-system） | `1.29.0` | Python 包构建后端 |

## 目录结构

```text
red-phoenix-packstudio/
├── .github/
│   └── workflows/
│       └── ci.yml                    # GitHub Actions CI：PR 验证前端/Rust/Python 测试及 Windows+macOS 打包构建；打 v* tag 产出安装包制品并发布 Release
├── AGENTS.md                         # Agent / 协作者工作约定（WIP=1、不提交、单位 mm）
├── LICENSE                           # PolyForm Noncommercial License 1.0.0（仅限非商业用途）
├── THIRD_PARTY_LICENSES.md           # 随包第三方依赖许可证声明（含 trimesh MIT、networkx BSD-3-Clause）
├── README.md                         # 项目说明、当前版本功能、锁定版本、目录结构、本地启动与打包/CI 验证命令
├── docs/
│   ├── acceptance-v1.md              # 一期全流程验收清单（可勾选、可记实测值）
│   ├── mesh-repair-spike.md          # pack-27 扫描模型网格修复选型验证报告（trimesh + networkx + DP 补洞）
│   ├── release-v1.0.0.md             # v1.0.0 发版说明、已知限制、安装与备份提醒
│   ├── release-v1.1.0.md             # v1.1.0 发版说明（向导、5 类演示案例、扫描导入/监听、近似 3D、品牌改版与已知限制）
│   ├── release-v1.2.0.md             # v1.2.0 发版说明（pack-21~25 扫描全流程、摆正、切片、取型双模式重设计与待验收说明）
│   └── release-v1.3.0.md             # v1.3.0 发版说明（pack-27~29 网格修复选型与实现、双模式总体预览统一与优化、未签名说明）
├── scripts/
│   ├── check_versions.py             # 语义化版本一致性校验（同步检查 5 处清单与 tag 版本）
│   ├── release_assets.py             # 发布制品整理与 SHA256SUMS 生成
│   ├── prepare_sidecar_bundle.py     # 跨平台随包独立 Python 3.13.17 侧车运行时打包与隔离冒烟测试
│   └── run_prepare_sidecar.mjs       # npm / Tauri beforeBuildCommand 跨平台调用包装器
├── index.html                        # Vite 入口页面（标题 PackStudio，含品牌首屏）
├── public/favicon.svg                # 品牌 favicon
├── package.json                      # 前端精确锁定依赖与 npm scripts
├── package-lock.json                 # npm 锁文件
├── tsconfig.json                     # 前端 TypeScript 配置
├── tsconfig.node.json                # Vite 配置文件 TypeScript 配置
├── vite.config.ts                    # Vite 开发端口（1420）与构建配置
├── src/                              # Vue 3 + TypeScript 桌面界面
│   ├── main.ts                       # 应用挂载入口
│   ├── App.vue                       # 主界面：新建向导 / 任务 / 取型 / 拼板批次 / 外箱装载 / 成本报表 / 材料库 / 设备库 / 使用流程 / 设置与关于十页签、品牌字标、版本显示与会话崩溃恢复
│   ├── style.css                     # 基础样式（无第三方 CSS 框架）
│   ├── styles/
│   │   ├── tokens.css                # PackStudio 品牌配色与设计令牌
│   │   └── capture-flow.css          # 取型双模式共享控件样式
│   ├── assets/brand/                 # PackStudio 矢量 Logo 资产（浅色/深色版 SVG）
│   ├── env.d.ts                      # Vite 类型声明
│   ├── components/
│   │   ├── ActionButton.vue          # 统一带加载动画与防重复点击按钮组件
│   │   ├── GlobalFeedbackOverlay.vue # 全局非阻塞耗时进度提示（超过约 1s 自动浮现，支持百分比/不定进度）与中文错误/成功 Toast
│   │   ├── ResizableRightPane.vue    # 统一右侧可调宽（320–720px）/可收起持久化侧栏容器（双击恢复默认宽度）
│   │   ├── NewTaskWizardWorkspace.vue # 新建向导页签：六步流程、五类器物预设、示例图、草稿续做、预览确认、作业单与 DXF 导出
│   │   ├── BrandWordmark.vue         # 品牌矢量 Logo 与字标组件
│   │   ├── TasksWorkspace.vue        # 任务页签：任务增删改查、未保存草稿自动恢复、设计绑定、箱体/囊匣尺寸计算（GB/T 23862）、包装单元标签批量 PDF、试装记录、未定版材料定稿校验与留痕、版本管理与 .rppack 导出导入
│   │   ├── TaskScanModelPanel.vue    # 三维扫描三步工作台（导入模型 / 摆正 / 生成分层）及任务详情紧凑面板
│   │   ├── ScanModel3DViewer.vue     # 扫描模型 Three.js 三维预览与三点定底面交互
│   │   ├── ScanLayerPreview.vue      # 扫描模型 Z 轴分层切片 2D 轮廓预览
│   │   ├── ScanWatchSettingsCard.vue # 设置页扫描导出目录监听配置
│   │   ├── ScanWatchPromptModal.vue  # 监听到新/更新模型文件后的导入确认弹窗
│   │   ├── CaptureWorkspace.vue      # 取型工作区：拍照/扫描互斥双模式、绑定任务上下文与锁定只读态、ArUco 标定、三视图与高度剖面、轮廓提取
│   │   ├── CaptureLayerPlanCard.vue / CaptureNestingCard.vue / CaptureExportCard.vue # 分层内衬、整板排版与导出面板组件
│   │   ├── SideViewEditor.vue        # 正面/侧面视图轮廓与标定编辑
│   │   ├── Overall3DPreview.vue      # 双模式统一总体 3D 预览组件（爆炸视图、按层隔离、高密网格预览）
│   │   ├── VisualHull3DPreview.vue   # 三视图近似 3D 预览与层截面偏差告警（复用 Overall3DPreview）
│   │   ├── BatchNestingWorkspace.vue # 拼板批次工作区
│   │   ├── CostReportWorkspace.vue   # 月度材料费报表
│   │   ├── CrateLoadingWorkspace.vue # 外箱装载工作区
│   │   ├── CrateLoading3DView.vue    # 外箱装载 3D 立体视图
│   │   ├── RulesAssistPanel.vue / RulesCheckDialog.vue / RulesThresholdCard.vue # 省料规则与合理性检查面板
│   │   ├── WorkflowGuideWorkspace.vue # 使用流程 13 步引导（接入 5 类演示案例）
│   │   ├── MaterialsWorkspace.vue    # 材料库页签：材料档案增删改、板厚规格（mm）、检测报告及定版状态管理
│   │   ├── EquipmentWorkspace.vue    # 设备库页签：振动刀/数控铣/激光/外协设备档案增删改（台面/切厚/刀宽 mm、输出格式与工艺约束）
│   │   └── SettingsWorkspace.vue     # 设置与关于页签：一键备份/二次确认安全恢复（含恢复前自动留底）、每日定时自动备份（保留 7 份，支持 NAS 路径）、扫描监听配置、演示数据导入与清除、版本号与运行环境详情
│   └── lib/
│       ├── asyncTask.ts              # 统一异步加载状态管理、防连点去重、超 1s 进度反馈与中文错误格式化工具
│       ├── boxCalc.ts                # 箱体/囊匣透明尺寸计算与 GB/T 23862 重量分档本地实时预览工具（单位 mm）
│       ├── wizardPresets.ts          # 新建向导五类器物预设与合成示例图生成
│       ├── scanTauri.ts              # 扫描模型导入/核对/监听配置的 Tauri 命令封装
│       └── tauri.ts                  # Tauri 命令调用封装（侧车、SQLite 任务/箱体计算/标签 PDF/试装/留痕/项目/材料/设备、标定、三视图/近似 3D、分层、排版与 .rppack 接口）
├── src-tauri/                        # Tauri 2 Rust 桌面壳
│   ├── Cargo.toml                    # Rust 精确锁定依赖
│   ├── Cargo.lock                    # Cargo 锁文件
│   ├── build.rs                      # Tauri 构建入口
│   ├── tauri.conf.json               # 窗口、图标、macOS .dmg / Windows .msi+.exe 打包、随包 sidecar-runtime 与 updater 预留配置
│   ├── capabilities/
│   │   └── default.json              # Tauri 2 默认窗口权限
│   ├── icons/                        # 应用图标（含 macOS .icns、Windows .ico 与多分辨率 PNG）
│   ├── resources/
│   │   └── sidecar-runtime/          # 打包阶段由 scripts/prepare_sidecar_bundle.py 组装的独立 Python 运行时（.gitignore 排除产物）
│   ├── migrations/
│   │   ├── 0001_init.sql             # 初始迁移
│   │   ├── 0002_capture_projects.sql # 取型项目与标定/阈值/外扩/容差参数持久化表
│   │   ├── 0003_manual_contour_nodes.sql # 手动修正轮廓节点（mm）持久化字段
│   │   ├── 0004_display_toggles.sql  # 画布图层显示开关持久化字段
│   │   ├── 0005_aruco_calibration.sql # ArUco 自动标定方式、标记中心距（mm）与透视校正参数持久化字段
│   │   ├── 0006_materials_and_layers.sql # 材料库表（内置 EPE-DEFAULT 未定版占位档案）与分层方案持久化字段
│   │   ├── 0007_equipment_and_nesting.sql # 设备档案表（内置振动刀-默认、外协-默认）与排版持久化字段
│   │   ├── 0008_tasks_and_trial_fittings.sql # 包装任务表、试装记录表、版本链与定稿审计留痕表
│   │   ├── 0009_app_settings.sql     # 系统设置、备份配置与崩溃恢复工作区会话表
│   │   ├── 0010_box_calculation.sql  # 箱体/囊匣内外尺寸计算结果（mm）、箱型与标签朝向/易碎标记字段
│   │   ├── 0011_nesting_batches_and_cost.sql # 拼板批次与成本数据
│   │   ├── 0012_outer_crates_and_loading.sql # 外箱规格与装载单
│   │   ├── 0013_three_view_and_orientation.sql # 三视图、近似 3D 与摆放朝向
│   │   ├── 0014_field_calibration.sql # 现场标定
│   │   ├── 0015_remnants_and_rules.sql # 余料与规则引擎
│   │   ├── 0016_scan_models.sql      # 扫描模型版本与监听配置
│   │   ├── 0017_scan_equipment.sql   # 三维扫描仪设备档案预置（POP 4 等 5 款）
│   │   ├── 0018_scan_model_pose.sql  # 扫描模型非破坏式摆正姿态（XYZ 旋转角与摆正后尺寸 mm）
│   │   ├── 0019_capture_mode.sql     # 任务取型模式持久化（photo / scan）
│   │   └── 0020_scan_model_repair.sql # 扫描模型非破坏式网格修复元数据与版本血缘
│   └── src/
│       ├── main.rs                   # 桌面可执行文件入口
│       ├── lib.rs                    # Tauri 初始化、应用信息/会话/备份/恢复/任务/取型/材料/设备/DXF 命令注册与集成/崩溃恢复测试
│       ├── demo_data.rs              # 5 类完整演示案例合成数据导入与按标记清除（不改业务计算）
│       ├── db.rs                     # SQLite 建库（WAL + FULL 耐久）、顺序事务迁移、VACUUM INTO 快照、安全替换与照片路径重定位
│       ├── tasks_db.rs               # 任务 CRUD、试装记录、未定版材料定稿校验与留痕、版本复制及 .rppack 数据库导入
│       ├── batches_db.rs             # 多任务拼板批次与成本数据
│       ├── loading_db.rs             # 外箱装载单数据
│       ├── rules_db.rs               # 省料规则与合理性检查配置
│       ├── scan_models_db.rs         # 任务扫描模型版本与监听配置
│       ├── scan_commands.rs          # POP 4 扫描模型导入、单位确认、核对与监听命令
│       ├── scan_watcher.rs           # Revo Scan 导出目录轮询监听与写稳定检测
│       ├── standard_data.rs          # 标准默认档案数据
│       ├── backup.rs                 # SQLite+照片一键备份、SHA-256 校验、二次确认恢复（恢复前自动留底）与每日自动备份调度（保留 7 份）
│       └── sidecar.rs                # Python 侧车进程生命周期管理（支持随包独立运行时与开发 venv、Windows 无黑窗 UTF-8 RPC）
└── sidecar/                          # Python 几何计算侧车进程
    ├── .python-version               # 锁定 Python 3.13.17
    ├── pyproject.toml                # Python 侧车配置与精确依赖声明
    ├── uv.lock                       # uv 锁文件
    ├── packstudio_sidecar/
    │   ├── __init__.py               # 服务名与版本号（1.3.0）
    │   ├── __main__.py               # `python -m packstudio_sidecar` 入口
    │   ├── calibration.py            # ArUco 标定板 PDF 生成、拍摄质量检查与四角透视正射校正
    │   ├── contour.py                # OpenCV 分割、像素-毫米标定、精确外扩与误差受控样条拟合
    │   ├── profile.py                # 三视图高度剖面提取与逐层缩放分配
    │   ├── visual_hull.py            # 三视图视觉外壳体素雕刻、近似 3D 网格与 STL 导出、层截面偏差校验
    │   ├── scan_model.py             # STL/OBJ/PLY 解析、单位异常检测、包围盒核对与演示瓶体 STL 生成
    │   ├── mesh_repair.py            # 扫描模型拓扑体检与非破坏式保守网格修复（重复/退化面清理、浮空碎片过滤与分体保护、法线统一、闭合洞补洞）
    │   ├── mesh_pose.py              # 扫描模型非破坏式摆正（PCA 自动建议、三点定底面与共享旋转变换）
    │   ├── mesh_slice.py             # 摆正后扫描模型 Z 轴分层切片与最大外轮廓并集生成（mm）
    │   ├── brand_logo.py             # 矢量品牌 Logo 路径与 PDF 绘制
    │   ├── rules_engine.py           # 省料规则引擎与合理性检查
    │   ├── multi_nesting.py          # 多任务拼板排版
    │   ├── crate_loading.py          # 外箱装载计算与装载作业单
    │   ├── loading_pdf.py            # 装载作业单 PDF
    │   ├── layers.py                 # 分层内衬自动算层与逐层独立缩放/外扩间隙几何计算（mm）
    │   ├── nesting.py                # 矩形包围盒整板排版、自动分板、精确轮廓碰撞校验、工艺警示与排版 DXF 导出（mm）
    │   ├── qrcode_gen.py             # 纯 Python ISO/IEC 18004 任务二维码生成器（Byte 模式，ECC-M）
    │   ├── pdf_fonts.py              # TrueType 中文字体子集嵌入与 /ToUnicode CMap 生成（作业单、标签与标定板 PDF 共用）
    │   ├── box_calc.py               # 箱体/囊匣内外尺寸透明公式计算与 GB/T 23862 按重分档箱型建议（mm）
    │   ├── label_pdf.py              # 多页包装单元标签 PDF 生成（A4 多枚拼版 / 单枚热敏尺寸可配、矢量二维码与朝向/易碎图标）
    │   ├── job_sheet.py              # 一页一任务 A4 作业单 PDF 生成（含品牌 Logo、样品照片、矢量轮廓、材料表、分层表、箱体尺寸、验收勾选与二维码）
    │   ├── outsource_pack.py         # 外协包 ZIP 打包（分层/排版 DXF + 作业单 PDF + 材料表 CSV/JSON + 清单说明）
    │   ├── project_package.py        # 本地单文件项目包 .rppack（ZIP 容器，含 manifest.json、照片、轮廓参数、图纸、作业单与 SHA-256 校验）
    │   ├── dxf_export.py             # ezdxf 毫米 DXF 导出（0.1mm 弦高抽稀、单层/一层一文件/一文件多图层、层号与材料未定版标记）
    │   └── server.py                 # stdio JSON-Lines 服务（含标定、三视图/近似 3D、扫描模型解析、分层、排版、装载、作业单、外协包、.rppack 与 DXF 导出方法）
    └── tests/
        ├── test_server.py            # 侧车协议单元测试
        ├── test_calibration.py       # A4/A3 标定板 PDF、透视校正精度（≤2mm）与拍摄质量检查单元测试
        ├── test_contour.py           # 标定、轮廓精度、+5mm 外扩与样条误差单元测试
        ├── test_dxf_export.py        # DXF 图层、毫米单位、方向一致性与尺寸精度单元测试
        ├── test_layers.py            # 分层算层、逐层改间隙/缩放、两种分层 DXF 导出、材料未定版标记与 0.1mm 抽稀单元测试
        ├── test_workshop.py          # 整板排版不重叠/自动分板、激光+EPE警告、QR解码、作业单 PDF 信息完整度与外协包 ZIP 单元测试
        ├── test_box_label.py         # 箱体/囊匣手算公式核对、GB/T 23862 分档与超档告警、作业单联动及 A4/热敏标签 PDF 单元测试
        └── test_project_package.py   # .rppack 打包/解包无损恢复、SHA-256 防篡改、路径穿越防护与 RPC 单元测试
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

启动后将打开标题为 **PackStudio** 的 macOS 桌面窗口（默认进入 **新建向导** 页签）：
- 顶部显示页签：**新建向导**（六步新建包装任务并生成作业单）、**任务**（包装任务全流程、扫描模型与 `.rppack` 项目文件）、**取型**（正射/三视图轮廓、近似 3D、分层内衬、整板排版与导出）、**拼板批次**、**外箱装载**、**成本报表**、**材料库**、**设备库**、**使用流程**、**设置与关于**。
- 在 **新建向导** 页签中可按平面书画 / 低矮瓷器 / 瓶体 / 青铜大件 / 异形摆件五类预设自动带出材料、板厚、间隙、设备与箱体余量，载入示例图快速体验，逐页完成三视图、标定轮廓、分层排版、近似 3D 与箱体预览，最后生成作业单 PDF 与排版 DXF；未完成的向导草稿会保存并可在下次续做。
- 在 **任务** 页签中可导入 POP 4 / Revo Scan 导出的 STL / OBJ / 网格 PLY 三维扫描模型：先做单位校验（异常时须人工选换算倍率），导入后以 Three.js 预览并与任务录入尺寸逐向核对（偏差 > 5 mm 标黄），同名模型可覆盖或另存新版本；可一键导入合成演示瓶体 STL。
- 在 **任务** 页签中可完成：
  1. 任务增删改查，字段涵盖文物名称、编号、类型、尺寸（长/宽/高 `mm`）、重量（`g`）、包装等级、状态（草稿 / 设计中 / 待试装 / 已定稿 / 已装箱）、负责人与绑定材料/设备。
  2. 点击任意任务的「打开设计」即跳转至 **取型** 页签并完整恢复该任务绑定的照片、标定、轮廓、分层、材料、设备与排版状态。
  3. 试装记录：上传试装照片（JPG/PNG）、填写贴合评价与间隙修正值（`mm`），支持一键将间隙修正应用到设计参数。
  4. 定稿与版本锁定：定稿时自动校验绑定材料状态——未定版材料默认拦截，强制通过必须勾选确认并填写理由永久记入审计留痕；定稿后锁定当前版本设计（只读），如需修改须点击「新建版本」创建 `v2/v3...` 可编辑副本；已定稿任务支持标记「已装箱」。
  5. 本地项目文件 `.rppack` 导出与导入：单文件 ZIP 容器（含 `manifest.json`、任务与设计参数、材料/设备档案快照、原始/校正/试装照片、DXF 图纸与作业单 PDF，带 SHA-256 校验）；换一台机器导入时自动恢复全部状态及缺失材料/设备档案。
- 在 **材料库** 页签中可完成：
  1. 维护材料档案（增删改、按类型/状态筛选与关键字搜索），涵盖名称、类型（表面 / 缓冲 / 阻隔 / 箱体）、牌号、供应商、密度（`kg/m³`）、板厚规格（`mm`）、pH、检测报告编号与有效期、状态（在用 / 未定版 / 停用）。
  2. 系统内置占位档案 `EPE-DEFAULT`（类型：缓冲，状态：未定版，板厚规格：`10 / 20 / 30 / 50 mm`）。
- 在 **设备库** 页签中可完成：
  1. 维护设备档案（增删改、按类型/状态筛选与关键字搜索），涵盖名称、类型（振动刀 / 数控铣 / 激光 / 外协）、型号、台面尺寸（`长 × 宽 mm`）、最大切厚（`mm`）、刀宽补偿（`mm`）、输出格式、状态。
  2. 系统内置两个占位档案：`振动刀-默认`（DXF 输出）与 `外协-默认`（导出外协包 ZIP）。
  3. 工艺约束：激光设备选用 EPE 材料时在工作区与作业单自动给出安全警告；数控铣仅建档案不生成刀路（输出格式锁定为「仅建档案」）。
- 在 **取型** 页签中可完成：
  1. 切换 **俯视图 / 正面图 / 侧面图** 三视图并编辑轮廓，提取高度剖面、同步测得高度到分层计算；三视图齐全后可生成 **近似 3D 预览**（体素视觉外壳，界面与导出的近似 STL 明确标注非测量级、不作为切割依据）并校验每层截面与设计轮廓偏差；另可添加/拖动层内支撑块（SUPPORT）。
  2. 在 **标定与透视校正** 面板生成可打印 **A4 / A3 ArUco 标定板 PDF**（`DICT_4X4_50`，四角 `ID 0/1/2/3`，印明标记中心距 `mm`、100 mm 校验尺、朝向十字线与 100% 实际大小打印说明）。
  3. 导入照片（JPG / PNG，支持点击导入或拖拽到画布）后自动检测四角 ArUco 标记并执行拍摄质量检查：识别成功则自动计算透视变换生成正射校正图、由标记中心距自动算出 `px/mm` 并直接进入轮廓分割管线；识别失败或质量异常时明确提示不合格项，并支持一键切回 **手动两点标定** 兜底。
  4. 使用 OpenCV 背景分割提取拍照主体轮廓（支持自动/暗主体/亮主体极性、阈值滑杆与自动 Otsu；`extract_subject_contour_px` 通过 `cv2.RETR_EXTERNAL` 仅取最大主体外轮廓并填充内部空洞，杯柄等镂空开口不输出内边界），以毫米坐标叠加显示原始拟合轮廓与包围盒长宽（`mm`），测量区同步显示当前标定方式（自动校正 / 手动两点）。
  5. 输入外扩间隙（`mm`）实时计算并叠加显示外扩轮廓（蓝色实线为原始拟合轮廓，红色虚线为外扩轮廓，并显示外扩包围盒及长宽增量）。
  6. 调整简化与样条拟合容差（默认 `0.5 mm`），右侧面板实时显示节点压缩比与实际最大拟合误差（`mm`），并支持手动拖动/删除轮廓节点。
  7. 在 **分层内衬方案（mm）** 面板选用材料档案（默认 `EPE-DEFAULT`）、输入器物高度（`mm`）与材料板厚（`mm`），自动计算层数（例如高度 `90 mm`、板厚 `30 mm` 自动生成 `3` 层 `L1/L2/L3`）并生成分层表；每层默认同外扩轮廓，支持逐层独立修改缩放比例（`%`）与间隙（`mm`），点击层行可在画布叠加高亮预览。选用「未定版」材料时，界面与导出文件自动附带 **「材料未定版」** 标记。
  8. 在 **设备与整板排版（mm）** 面板选用设备档案、输入板材长宽与留边/间距（`mm`），将多层轮廓排到整张板材上（矩形包围盒排版 + 精确轮廓碰撞校验），实时预览排版图并显示利用率与最小间距；单板排不下时明确提示并自动分板，支持导出整板排版 DXF。
  9. 在 **导出 DXF / 作业单 / 外协包（mm）** 面板支持：
     - 导出分层/单层 DXF（**一文件多图层** `L1_CUT/L1_MARK/L1_DIM…` 或 **一层一个文件** `*_L1.dxf…`，弦高误差 `≤ 0.1 mm`）；
     - 导出 **作业单 PDF（一页一任务 A4）**：含样品照片、矢量轮廓图与关键尺寸、材料表、分层表、间隙参数、设备档案名、试装验收勾选栏与任务二维码（内容为任务编号文本）；
     - 导出 **外协包 ZIP**：将分层/排版 DXF + 作业单 PDF + 材料表（CSV / JSON）及清单说明打包为 `.zip`。
- 底部状态栏显示 Python 侧车进程信息及本地 SQLite 迁移版本（当前 `v20`，启用 `WAL` + `synchronous=FULL` 耐久模式），标定、轮廓、分层方案、排版、箱体/囊匣计算、材料/设备档案、任务与工作区会话上下文均持久化至本地 SQLite，异常强杀重启后自动恢复。
- 在 **设置与关于** 页签中可完成：
  1. 配置备份目录（支持本地目录或 NAS 共享目录，如 `\\NAS\packstudio` / `/Volumes/NAS/packstudio`）及每日定时自动备份（默认保留最近 `7` 份，仅清理过期自动备份、不删手动备份）。
  2. 一键备份 SQLite（`VACUUM INTO` 一致性快照）与所有照片目录到带时间戳的文件夹并附带 SHA-256 校验清单。
  3. 从任意备份恢复：恢复前自动执行 SHA-256 与 SQLite 完整性校验，弹出数据对比确认框，确认后自动为当前本地数据保存一份完整安全副本到 `pre_restore_backups/`，再写入恢复数据并自动重定位跨机器照片路径。
  4. 查看 **关于 PackStudio**：语义化版本号、平台/架构、侧车运行模式（随包内置独立运行时 / 开发 venv）、数据库与照片目录路径及预留的手动升级 / updater 配置位说明。
  5. **扫描监听配置**：指定 Revo Scan 导出目录并开启文件夹监听，新出现或写入稳定的 STL / OBJ / PLY 模型会弹窗提示，可导入当前/已有任务、覆盖或另存新版本，或新建任务并导入。
  6. **全流程演示数据**：一键导入 **5 类完整演示案例**（平面书画草稿、低矮瓷器待试装、三视图瓶体设计中、异形摆件已定稿、大件青铜鼎已装箱），各带合成三视图、轮廓、分层、材料与设备绑定、近似 3D 与失败修正留痕；另有在用/未定版材料、振动刀/外协设备、2 个拼板批次、余料与 2 个外箱装载单，支撑双月成本报表。重复导入不重复建档。一键清除只删除带「演示」标记的记录和 `ps-demo-*.png`，不删除真实任务、内置档案和其他照片。

## 本地打包安装包（macOS `.dmg` / Windows `.msi` + `.exe`）

PackStudio 打包时会自动通过 `npm run bundle:sidecar` 将 `uv` 托管的可重定位 Python `3.13.17` 独立运行时、锁定依赖（OpenCV / NumPy / ezdxf / fontTools / trimesh / networkx）及 `packstudio_sidecar` 打包进 Tauri 资源目录 `sidecar-runtime/`，安装后双击图标即可直接使用，**不依赖目标机器本机 Python 或 Node.js 环境**。

```bash
# macOS 产出 .dmg 与 .app（位于 src-tauri/target/release/bundle/dmg/）
source "$HOME/.cargo/env"
npm run tauri build -- --bundles dmg,app

# Windows 产出 .msi 与 NSIS .exe（位于 src-tauri/target/release/bundle/msi/ 与 nsis/）
npm run tauri build -- --bundles msi,nsis
```

## ArUco 标定板规格与拍摄质量检查阈值

### 标定板规格（单位：mm）

| 规格 | 纸张尺寸（横向） | ArUco 字典与 ID | 单个标记边长 | 标记中心距（水平 × 垂直） | 校验与朝向元素 |
| --- | --- | --- | --- | --- | --- |
| `A4` | `297.0 × 210.0 mm` | `DICT_4X4_50`（`0` 左上 / `1` 右上 / `2` 右下 / `3` 左下） | `30.0 mm` | `240.0 × 150.0 mm` | `100 mm` 校验尺 + 中心朝向十字线（`TOP / 上`） |
| `A3` | `420.0 × 297.0 mm` | `DICT_4X4_50`（`0` 左上 / `1` 右上 / `2` 右下 / `3` 左下） | `40.0 mm` | `340.0 × 220.0 mm` | `100 mm` 校验尺 + 中心朝向十字线（`TOP / 上`） |

> 打印时务必选择 **100% 实际大小（关闭缩放/适配页面）**，打印完成后用钢尺实测板面 `100 mm` 校验尺确认无缩放误差；若以屏幕显示拍摄，可在界面将标定板设为 **自定义** 并填入实测标记中心距（`mm`）。

### 拍摄质量检查阈值常量

以下阈值以常量形式定义在 [sidecar/packstudio_sidecar/calibration.py](sidecar/packstudio_sidecar/calibration.py) 中，任一项超阈值即在界面提示重拍并标明具体不合格项：

| 检查项 | 常量名 | 默认阈值 | 判定规则 |
| --- | --- | --- | --- |
| 清晰度归一化最大边长 | `QUALITY_EVAL_MAX_DIM_PX` | `1200`（px） | 计算拉普拉斯方差前若图像长边大于 `1200 px`，先等比缩放至 `1200 px`，确保不同像素相机阈值一致 |
| 画面模糊（拉普拉斯方差） | `QUALITY_MIN_LAPLACIAN_VAR` | `60.0` | `cv2.Laplacian(gray_eval, CV_64F).var() < 60.0` 判定为 **画面模糊**，提示重新对焦拍摄 |
| 过曝像素灰度阈值 | `QUALITY_OVEREXPOSED_GRAY_THRESHOLD` | `250`（0–255） | 灰度值 `≥ 250` 的像素计为过曝/强反光像素 |
| 强反光（过曝像素占比） | `QUALITY_MAX_OVEREXPOSED_RATIO` | `0.15`（15.0%） | 过曝像素占比 `> 15.0%` 判定为 **强反光/过曝**，提示调整灯光角度或降低曝光后重拍 |
| 标记缺角（四角完整度） | `QUALITY_REQUIRED_MARKER_COUNT` | `4`（`ID 0/1/2/3`） | 有效识别的 `DICT_4X4_50` 四角标记数量 `< 4` 判定为 **标记缺角**，列出缺失角标 ID，提示消除遮挡重拍并支持一键切回手动两点标定 |

> 可选环境变量覆盖：
> - `PACKSTUDIO_SIDECAR_PYTHON`：指定 Python 解释器路径（默认自动使用 `sidecar/.venv/bin/python`）
> - `PACKSTUDIO_DB_PATH`：指定本地 SQLite 数据库文件路径
> - `PACKSTUDIO_PDF_CJK_FONT`：可选覆盖 PDF 嵌入中文字体的 TrueType（`.ttf`/`.ttc`）路径（默认自动选用系统 TrueType 中文字体并做子集嵌入）

## 验证与 CI 自检命令（本地与 GitHub Actions 一致）

GitHub Actions 工作流定义在 [.github/workflows/ci.yml](.github/workflows/ci.yml)：
- **所有 PR**：自动运行 `Frontend Build`（含语义化版本一致性校验）、`Python Sidecar Unittest`、`Rust Cargo Test` 及 `Package Build (macos)`、`Package Build (windows)`（分别验证 macOS `.dmg` 与 Windows `.msi`/`.exe` 可完整打包，并在 Windows 上额外运行 Python 与 Rust 全量测试）。
- **打版本 tag（如 `v1.3.0`）**：自动校验 tag 与 5 处清单版本一致，产出 macOS `.dmg` 与 Windows `.msi`/`.exe` 安装包制品与 `SHA256SUMS` 校验文件，并上传至 Actions Artifacts 及 GitHub Release。版本 tag 由人工在合并后执行。

本地自检请先安装锁定依赖（`npm ci` 与 `(cd sidecar && uv sync --frozen)`），再执行以下命令：

```bash
# 0. 校验语义化版本一致性
python3 scripts/check_versions.py

# 1. 前端 TypeScript 检查与 Vite 构建（CI Job: Frontend Build）
npm run build

# 2. 组装独立 Python 侧车运行时并执行隔离冒烟测试
npm run bundle:sidecar

# 3. Rust SQLite 迁移、备份/恢复、强杀崩溃恢复与 Rust↔Python 侧车集成测试（CI Job: Rust Cargo Test）
source "$HOME/.cargo/env"
cargo test --manifest-path src-tauri/Cargo.toml

# 4. Python 几何/排版/作业单/外协包/.rppack 侧车单元测试（CI Job: Python Sidecar Unittest）
(cd sidecar && .venv/bin/python -m unittest discover -s tests -v)
```

## 许可协议

本项目采用 [PolyForm Noncommercial License 1.0.0](./LICENSE) 协议发布：**仅限非商业用途使用，禁止任何形式的商业使用；如需用于商业用途，请另行联系作者获取商业授权。** 完整条款详见根目录 [LICENSE](./LICENSE) 文件；随包分发的第三方开源组件许可证声明见 [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md)。
