# 扫描模型网格修复选型验证报告（pack-27-mesh-repair-spike）

> **切片范围**：仅做技术选型验证与原型实测，不接入产品界面、不修改版本号、不向正式依赖清单（`sidecar/pyproject.toml` / `sidecar/uv.lock`）添加任何包。所有几何尺寸单位严格统一为**毫米（mm）**。

---

## 1. 背景与验证目标

POP 4 / Revo Scan 导出的三维扫描网格在实拍文物时经常出现以下五类缺陷，直接破坏 PackStudio 下游的包围盒核对、自动摆正（`mesh_pose.py`）和分层切片（`mesh_slice.py`）：

1. **破洞（Holes）**：转盘接触底面盲区（大洞）、釉面反光/遮挡处局部扫漏（曲面洞/非凸洞/小洞）——水平切片经过洞口时会产生开放折线端点（实测 Z=145 mm 处 `open_endpoints = 2`），导致内衬腔体轮廓失真。
2. **孤立碎片（Isolated Fragments）**：转盘边缘、夹具或手部残留的浮空噪点块——直接撑大包围盒与切片外包络（实测外偏 15~30 mm 的浮块可使包围盒虚增 **+46.5 mm**、单层切片跨度虚增 **+31.5 mm**）。
3. **法线翻转（Inverted Normals / Inconsistent Winding）**：局部三角面绕序反向，导致自动摆正的底面支撑法线判别失准、Three.js 渲染发黑。
4. **重复面（Duplicate Faces）**：同序或反序重叠面片，制造虚假非流形边与切片分叉端点（实测 Z=145 mm 处 `branch_endpoints = 6`）。
5. **退化面（Degenerate Faces）**：零面积共线面或重复顶点面，引发法线除零与拓扑算法异常。

PackStudio 当前侧车运行环境锁定为 **Python 3.13.17 + `numpy==2.5.5` + `opencv-python-headless==5.1.0.95` + `ezdxf==1.4.5`**，通过 `scripts/prepare_sidecar_bundle.py` 将独立 Python 与 `site-packages` 整包打入 Tauri 安装包（Windows `msi/nsis`、macOS `dmg/app`），且项目采用 **`PolyForm Noncommercial License 1.0.0`** 并保留未来商业授权通道。本验证从**修复能力、许可证合规、安装包体积与随包分发难度、维护活跃度、合成破模型实测数据**五个维度对候选库进行实跑评估。

---

## 2. 候选库综合对比

本轮实测覆盖 4 个必选候选（`trimesh`、`PyMeshLab`、`pymeshfix`、`Open3D`）及 1 个补充评估候选（`libigl`）；另对 `trimesh + networkx` 分别验证了原生补洞（`use_fan=False/True`）与**叠加轻量 Liepa (2003) 最小面积动态规划边界环补洞（约 90 行纯 NumPy）**的表现。

> **体积计量口径**：以当前侧车既有基础依赖 `numpy==2.5.5` 为基线（原始 19.79 MB，经 `prepare_sidecar_bundle.py` 裁剪 `__pycache__/tests/.pyc/.c/.h` 后为 12.71 MB），在独立 Python 3.13.17 虚拟环境中实测新增依赖的**压缩 wheel 大小（PyPI 实查）**与**裁剪后解压增量（macOS arm64 实测）**。作为参照，现有侧车全部依赖压缩 wheel 合计约 **37~42 MB（macOS arm64） / 63.5 MB（Windows x64）**。

| 评估维度 | **trimesh 5.2.6 + networkx 3.7**（+ 90 行 DP 补洞，**推荐**） | **trimesh 5.2.6 + networkx 3.7**（仅原生 API） | **PyMeshLab 2025.7.post1** | **pymeshfix 0.18.1** | **Open3D 0.20.0 / 0.19.0** | **libigl 2.6.3**（补充候选） |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **补洞能力** | **高**（简单闭合洞 ≤256 边全闭合，含底面大洞与非凸 L 形曲面洞，100% 水密） | **弱**（默认仅补 3~4 边小洞；开 `use_fan=True` 在大洞/非凸洞产生重复面与非流形边） | **极强**（VCGlib `meshing_close_holes`，支持面积/曲率补洞与细分） | **极强**（MeshFix v2.1 全局水密闭洞+消除自交，会轻微重网格增面） | **不可用**（legacy 无补洞；0.19.0 Tensor `fill_holes` 写坏顶点坐标至 `1e19~1e36` 且不闭底面大洞） | **无**（仅提供 `boundary_loop` 检测，无内置补洞算子） |
| **去孤立碎片** | **完备**（`mesh.split(only_watertight=False)` 按面数/体积保留主件或按阈值过滤） | **完备**（同左；注意无 `networkx`/`scipy` 时 `split` 会直接报 `ImportError`） | **完备**（按连通分量拆分或按面数/直径阈值删除） | **较强但刚性**（`remove_smallest_components=True` 强制仅留最大分量） | **完备**（`cluster_connected_triangles`） | **完备**（`facet_components`） |
| **法线统一** | **完备**（`fix_winding` + 闭合有符号体积外法线校正） | **完备**（依赖 `networkx` 做 BFS 绕序统一） | **完备**（`meshing_re_orient_faces_coherently` + 体积定向） | **完备**（输出强制一致外法线） | **基本可用**（`orient_triangles` 需配合体积检查定向） | **部分**（`bfs_orient`，残留非流形边时无法保证外法线一致） |
| **重复/退化面清理** | **完备**（`merge_vertices` + `unique_faces` + `nondegenerate_faces`） | **完备**（同左） | **完备**（重复点/面、空面、非流形边/点清理齐全） | **完备**（全局拓扑重建消除全部重复/退化/非流形） | **较完备**（legacy 去重/退化/非流形边清理完备） | **一般**（需自写退化/重复面过滤，且未自动清理非流形边） |
| **许可证** | **MIT** (`trimesh`) + **BSD-3-Clause** (`networkx`) | **MIT** + **BSD-3-Clause** | **GPL-3.0**（强传染性 Copyleft） | **GPL-3.0 / AGPL-3.0**（PyPI 标 AGPLv3，包内 `LICENSE` 为 GPLv3；MeshFix 明确禁免费商用） | **MIT** | **MPL-2.0**（包内另附 `LICENSE.GPL` 需核查静态链接模块） |
| **桌面应用随包分发合规性** | **完全允许**（兼容 PolyForm Noncommercial 1.0.0 及未来商业授权） | **完全允许** | **不兼容 / 阻塞**（GPLv3 §7 禁止附加非商业限制，与 PolyForm 冲突且阻塞商业分发） | **不兼容 / 阻塞**（同左，且上游明确商用需另购商业授权） | 允许（MIT） | 需法务核查 `LICENSE.GPL`（若仅 MPL-2.0 可兼容，但缺补洞能力） |
| **压缩 wheel 体积（macOS arm64 / Win x64）** | **2.77 MB / 2.77 MB**（纯 Python `py3-none-any`） | **2.77 MB / 2.77 MB** | **61.98 MB / 52.65 MB** | **1.26 MB / 1.44 MB** | **52.04 MB / 73.91 MB**（另加 59 个传递依赖；**无 macOS x86_64 wheel**） | **11.65 MB / 19.30 MB**（另需 `scipy` 19.5~34.9 MB） |
| **裁剪后解压增量（实测）** | **+6.05 MB**（`trimesh` 2.00 + `networkx` 4.04 MB） | **+6.05 MB** | **+159.03 MB**（含 Qt5 框架与大量插件） | **+2.18 MB** | **+252.12 MB**（Py3.13 共 60 包；Py3.12 0.19.0 高达 **619 MB**） | **+76.77 MB**（含 `scipy` +50.6 MB） |
| **随包分发难度与动态库实测** | **极低**：纯 Python、零 `.so/.dll/.dylib`、零外部动态库 | **极低** | **高**：`otool -L` 检出大量 Qt5 插件引用 `/opt/homebrew/opt/qt@5/...`，且体积令安装包翻倍 | **低**：零外部动态库，但受协议阻断 | **极高 / 阻塞**：**0.20.0 macOS arm64 wheel 硬链接 `/opt/homebrew/opt/libusb/lib/libusb-1.0.0.dylib`**，无 Homebrew 机器导入直接 `dlopen` 崩溃；0.19.0 无 Py3.13 wheel | **中**：依赖 `scipy` gfortran 动态库 |
| **维护活跃度与 Py3.13 + NumPy 2.5.5 兼容** | **极高**：`trimesh 5.2.6`（2026-12-21）、`networkx 3.7`；Py3.13.17 + NumPy 2.5.5 实测通过 | **极高** | **活跃**：`2025.7.post1`（2026-01-30）；Py3.13.17 + NumPy 2.5.5 实测通过 | **较活跃**：`0.18.1`（2026-04-23，`cp312-abi3`）；Py3.13.17 + NumPy 2.5.5 实测通过 | **较慢且打包失修**：`0.20.0`（2026-09-16）Py3.13 macOS 无法导入；`0.19.0` 仅支持到 Py3.12 + NumPy < 2.3 | **活跃**：`2.6.3`（2026-09-01，`cp312-abi3`）；Py3.13.17 + NumPy 2.5.5 实测通过 |

> **其他预筛排除项**：
> - **VTK / PyVista**（`vtk 9.7.3`，BSD-3-Clause）：具备 `vtkFillHolesFilter` 等算子，但单包压缩 wheel 即达 **98.2 MB（macOS arm64）/ 76.7 MB（Windows x64）** 且强制依赖 `matplotlib`，解压后超 250~350 MB，对桌面端安装包过重。
> - **MeshLib**（`meshlib 3.2.0.75`）：采用专有协议 `LicenseRef-MeshLib`，商业用途需购买付费授权且非开源随包分发条款受限，阻塞 PackStudio 商业化授权路径。

---

## 3. 合成破模型实测验证

### 3.1 测试集与缺陷构造（全量单位：mm）

原型脚本位于 [docs/spike/](file:///Users/headplan/orca/workspaces/red-phoenix-packstudio/pack-27-mesh-repair-spike/docs/spike/)：
- [generate_defective_meshes.py](file:///Users/headplan/orca/workspaces/red-phoenix-packstudio/pack-27-mesh-repair-spike/docs/spike/generate_defective_meshes.py)：确定性生成 3 组干净水密真值模型及对应的破损 STL。
- [mesh_metrics.py](file:///Users/headplan/orca/workspaces/red-phoenix-packstudio/pack-27-mesh-repair-spike/docs/spike/mesh_metrics.py)：独立纯 NumPy 中立评估器（所有候选输出均用同一套标准度量，避免库“自己给自己打分”）。
- [benchmark_candidates.py](file:///Users/headplan/orca/workspaces/red-phoenix-packstudio/pack-27-mesh-repair-spike/docs/spike/benchmark_candidates.py)：支持在各候选独立虚拟环境中隔离运行并输出 JSON 指标。

3 组合成测试模型均对齐 PackStudio 业务场景与尺寸基准：

| 用例 | 干净真值规格（mm） | 真值顶点 / 面数 | 真值体积（mm³） | 注入的合成缺陷（固定随机种子） | 破损模型状态（修复前） |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`bottle_std`**<br>演示瓶体（梅瓶） | 120.0 × 120.0 × 240.0 | 1,026 / 2,048 | 1,716,004 | 底面转盘大洞（64 边）+ 腹壁曲面洞 + 肩部小洞；3 组浮空碎片（外偏 15~24 mm）；15% 面法线翻转；3% 重复面（同序+反序）；12 个零面积退化面 | V=1,053, F=2,061；包围盒虚增至 **166.5×166.5×258.5 mm（偏差 +46.5 mm）**；边界边 97、非流形边 179、4 连通分量、59 重复面、12 退化面 |
| **`ornament_irregular`**<br>异形摆件（凹腰带耳） | 160.0 × 110.0 × 90.0 | 2,306 / 4,608 | 818,626 | 底面大洞（72 边）+ **非凸凹腰 L 形破洞**（专测扇形补洞失效）+ 背面小洞；3 组浮空碎片；15% 法线翻转；3% 重复面；12 个退化面 | V=2,333, F=4,611；包围盒虚增至 **206.5×156.5×108.5 mm（偏差 +46.5 mm）**；边界边 129、非流形边 393、4 连通分量、133 重复面、12 退化面 |
| **`bottle_dense`**<br>高密扫描瓶体 | 120.0 × 120.0 × 240.0 | 16,386 / 32,768 | 1,721,208 | 底面大洞（128 边）+ 腹壁高密曲面洞 + 肩部小洞；3 组浮空碎片；15% 法线翻转；3% 重复面；12 个退化面 | V=16,413, F=33,356；包围盒虚增至 **166.5×166.5×258.5 mm（偏差 +46.5 mm）**；边界边 189、非流形边 2,855、4 连通分量、972 重复面、12 退化面 |

> 另加跑 1 组 10 万面级压力测试（`bottle_100k`，99,574 面、259 边底面大洞 + 84 边腹壁洞），专门评估推荐方案在 POP 4 较高精度导出下的耗时上限。

### 3.2 实测结果汇总

测试环境：Apple Silicon（arm64）macOS，Python 3.13.17（Open3D 0.19.0 因无 Py3.13 wheel 降级在 Python 3.12.16 中运行；Open3D 0.20.0 在 Python 3.13.17 下 `import open3d` 直接报 `Library not loaded: /opt/homebrew/opt/libusb/lib/libusb-1.0.0.dylib`）。

#### 用例 1：`bottle_std`（演示梅瓶，真值 120.0 × 120.0 × 240.0 mm，V=1,026 / F=2,048）

| 候选方案 | 冷启动 import | 修复耗时 | 修复后 V / F | 包围盒最大偏差 | 水密 | 剩余边界边 / 非流形边 | 连通分量 / 外法线 | 剩余重复 / 退化面 | 体积误差 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| *修复前（破模型）* | — | — | 1,053 / 2,061 | **46.50 mm** | 否 | 97 / 179 | 4 / 否 | 59 / 12 | — |
| **`trimesh + DP补洞`（推荐）** | 60.8 ms | **78.6 ms** | 1,024 / 2,044 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.015%** |
| `trimesh` 原生（`use_fan=False`） | 58.3 ms | 43.2 ms | 1,024 / 1,969 | 0.00 mm | 否 | 79 / 0 | 1 / 是 | 0 / 0 | 1.480% |
| `trimesh` 原生（`use_fan=True`） | 59.1 ms | 45.1 ms | 1,024 / 2,044 | 0.00 mm | 否 | 0 / **1** | 1 / **否** | **1** / 0 | 0.060% |
| `PyMeshLab`（`selfintersection=False`） | 194.8 ms | **4.6 ms** | 1,025 / 2,046 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.017%** |
| `pymeshfix` | 4.5 ms | 91.6 ms | 1,136 / 2,268 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.030%** |
| `Open3D 0.19` Tensor `fill_holes` | 750.7 ms | 4.5 ms | 1,023 / 1,969 | **6.15e36 mm（顶点内存破坏）** | 否 | 83 / 0 | 1 / 是 | 0 / 0 | 失效 |
| `Open3D 0.19` Legacy（无补洞） | 757.4 ms | 3.1 ms | 1,023 / 1,938 | 0.00 mm | 否 | 144 / 0 | 1 / 是 | 0 / 0 | 2.980% |
| `libigl 2.6.3`（无补洞） | 45.3 ms | 3.5 ms | 1,028 / 1,972 | 0.00 mm | 否 | 89 / **3** | 1 / **否** | 0 / 0 | 1.489% |

> 注：`PyMeshLab` 若保持默认 `selfintersection=True`，在 `bottle_std` 共线退化边附近会跳过 1 个 4 边小洞（剩余 `bnd=4`）；改为 `selfintersection=False` 后 3 组用例全部水密。

#### 用例 2：`ornament_irregular`（异形摆件含非凸 L 形破洞，真值 160.0 × 110.0 × 90.0 mm，V=2,306 / F=4,608）

| 候选方案 | 修复耗时 | 修复后 V / F | 包围盒最大偏差 | 水密 | 剩余边界边 / 非流形边 | 连通分量 / 外法线 | 剩余重复 / 退化面 | 体积误差 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| *修复前（破模型）* | — | 2,333 / 4,611 | **46.50 mm** | 否 | 129 / 393 | 4 / 否 | 133 / 12 | — |
| **`trimesh + DP补洞`（推荐）** | **145.8 ms** | 2,280 / 4,556 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.016%** |
| `trimesh` 原生（`use_fan=False`） | 91.5 ms | 2,280 / 4,445 | 0.00 mm | 否 | 117 / 0 | 1 / 是 | 0 / 0 | 0.177% |
| `trimesh` 原生（`use_fan=True`） | 92.5 ms | 2,280 / 4,556 | 0.00 mm | 否 | 0 / **2** | 1 / **否** | **2** / 0 | 0.103% |
| `PyMeshLab` | **7.1 ms** | 2,280 / 4,556 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.006%** |
| `pymeshfix` | 396.2 ms | 2,820 / 5,636 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.003%** |
| `Open3D 0.19` Tensor `fill_holes` | 8.5 ms | 2,280 / 4,546 | **1.83e37 mm（顶点内存破坏）** | 否 | 20 / 1 | 1 / 否 | 1 / 0 | 失效 |
| `Open3D 0.19` Legacy（无补洞） | 6.4 ms | 2,280 / 4,350 | 0.00 mm | 否 | 276 / 0 | 1 / 是 | 0 / 0 | 2.698% |
| `libigl 2.6.3`（无补洞） | 6.5 ms | 2,283 / 4,448 | 0.00 mm | 否 | 123 / **3** | 1 / **否** | 0 / 0 | 0.177% |

#### 用例 3：`bottle_dense`（高密 32,768 面瓶体，真值 120.0 × 120.0 × 240.0 mm，V=16,386 / F=32,768）

| 候选方案 | 修复耗时 | 修复后 V / F | 包围盒最大偏差 | 水密 | 剩余边界边 / 非流形边 | 连通分量 / 外法线 | 剩余重复 / 退化面 | 体积误差 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| *修复前（破模型）* | — | 16,413 / 33,356 | **46.50 mm** | 否 | 189 / 2,855 | 4 / 否 | 972 / 12 | — |
| **`trimesh + DP补洞`（推荐）** | **888.0 ms** | 16,267 / 32,530 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.025%** |
| `trimesh` 原生（`use_fan=False`） | 690.4 ms | 16,267 / 32,354 | 0.00 mm | 否 | 180 / 0 | 1 / 否 | 0 / 0 | 0.750% |
| `trimesh` 原生（`use_fan=True`） | 703.2 ms | 16,267 / 32,530 | 0.00 mm | 否 | 0 / **2** | 1 / **否** | **2** / 0 | 0.036% |
| `PyMeshLab` | **51.5 ms** | 16,267 / 32,530 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.029%** |
| `pymeshfix` | 209.5 ms | 17,424 / 34,844 | **0.00 mm** | **是** | **0 / 0** | **1 / 是** | **0 / 0** | **0.025%** |
| `Open3D 0.19` Tensor `fill_holes` | 56.7 ms | 16,264 / 32,450 | 0.00 mm（显式 Float32 下同样崩溃至 `3.69e19`） | 否 | 172 / 0 | 1 / 是 | 0 / 0 | 0.235% |
| `Open3D 0.19` Legacy（无补洞） | 45.1 ms | 16,264 / 31,706 | 0.00 mm | 否 | 1,330 / 0 | 1 / 是 | 0 / 0 | 2.809% |
| `libigl 2.6.3`（无补洞） | 53.4 ms | 16,270 / 32,355 | 0.00 mm | 否 | 190 / **3** | 1 / **否** | 0 / 0 | 0.764% |

#### 补充验证：10 万面压力测试与下游水平切片闭环校验

1. **10 万面压力测试（`bottle_100k`，99,574 面，259 边底面洞 + 84 边腹壁洞）**：
   `trimesh + DP补洞` 全流程耗时 **2,911.7 ms**，结果 **100% 水密**：
   - 加载 `89.7 ms` → 清理重/退化面 `33.1 ms` → 去碎片 `237.4 ms` → `fix_winding` `1,785.0 ms`（占 61%，正式切片可改用纯 NumPy/deque BFS 将 10 万面压至 ~1.3 s）→ DP 补洞 `741.6 ms` → 外法线校正 `24.9 ms`。
2. **下游水平切片截面检验（模拟 `mesh_slice.py`）**：
   - 浮空碎片高度 `Z = 84.0 mm`：破模型截面 X 跨度被撑宽至 **139.500 mm**（真值 **108.000 mm**，虚增 **+31.500 mm**）；经 `trimesh + DP补洞` 修复后精确恢复 **108.000 mm**。
   - 腹壁破洞高度 `Z = 145.0 mm` / `155.0 mm`：破模型产生 **2 个开放端点 + 6 个分叉端点**；修复后恢复为 **0 开放端点、0 分叉端点**，跨度与真值（119.089 mm / 117.978 mm）完全一致。

---

## 4. 选型结论与淘汰理由

### 4.1 推荐方案

**推荐采用：`trimesh`（MIT）+ `networkx`（BSD-3-Clause）作为网格读写、焊接、去重/退化、连通分量去碎片与绕序基础层，叠加模块内约 90 行纯 NumPy 的 Liepa (2003) 最小面积动态规划边界环补洞器（带共线零面积惩罚与安全阈值保护）。**

核心理由（均由实测数据支撑）：
1. **许可证唯一兼顾当前与未来分发**：PackStudio 当前采用 `PolyForm Noncommercial License 1.0.0` 并预留商业授权；`trimesh`（MIT）+ `networkx`（BSD-3-Clause）与现有 `numpy`/`opencv`/`ezdxf` 完全一致，零 Copyleft 风险。
2. **安装包体积增量极小、零跨平台动态库风险**：两包均为 `py3-none-any` 纯 Python 包，压缩 wheel 仅 **+2.77 MB**，裁剪后解压仅 **+6.05 MB**（占现有侧车体积不到 8%），不引入 `scipy`（+52.6 MB）或任何 C++/Qt/libusb 动态库，Windows / macOS arm64 / macOS x86_64 零额外打包改造。
3. **几何精度与水密率追平工业级 C++ 标杆**：在全部 3 组合成破模型（含非凸 L 形破洞和 3.2 万面高密模型）与 10 万面压力测试中均实现 **100% 水密、0.00 mm 包围盒偏差、0.015%~0.025% 体积误差**，且**原封不动保留未受损区域的原始顶点与面片**（不像 `pymeshfix` 重网格化增面 10%~22%）。
4. **控制自研复杂度边界**：并非从零手写完整网格修复引擎——网格拓扑/去重/连通分量/法线由成熟的 `trimesh + networkx` 承担，自研代码严格收口在“单条简单闭合边界环的最小面积三角剖分”这一经典、可形式化单测的纯几何子问题（~90 行 NumPy），超阈值或遇到复杂非流形边界直接保守跳过并提醒人工处理，规避手写全局重网格/自交修复的高风险。

### 4.2 否掉的候选及原因

- **否决 `PyMeshLab`**：虽然几何修复能力与速度最强（4.6~51.5 ms，全水密），但存在两条硬阻塞：① **GPL-3.0 协议**与 PackStudio 的 `PolyForm Noncommercial 1.0.0`（GPLv3 §7 禁止附加非商业条款）及未来商业分发冲突；② 随包解压体积 **+159.03 MB**（内含 Qt5 整套插件且 `otool -L` 检出多处 `/opt/homebrew/opt/qt@5/...` 路径），导致桌面安装包体积直接翻倍。
- **否决 `pymeshfix`**：虽然体积很小（+2.18 MB）且水密能力强（0.003%~0.03% 体积误差），但 ① **GPL-3.0 / AGPL-3.0 协议**（且底层 MeshFix 明确声明商用需另购商业授权）同样构成随包分发硬阻塞；② 算法设计为强制输出单一闭合多面体的激进重网格器（`ornament_irregular` 面数从 4,608 增至 5,636，+22.3%），无法对“多独立部件文物”或“开放器口”做保守局部修复。
- **否决 `Open3D`**：虽然为 MIT 协议，但工程与算法双双不达标：① **`0.20.0` macOS arm64 官方 wheel 硬链接 `/opt/homebrew/opt/libusb/lib/libusb-1.0.0.dylib`**，无 Homebrew 机器导入直接崩溃，且放弃了 macOS x86_64 wheel；② `0.19.0` 不支持 Python 3.13；③ 引入 60 个传递依赖（Dash/Flask/Plotly/IPython/ipywidgets），裁剪后体积暴增 **+252.12 MB（Py3.13）/ 619 MB（Py3.12）**；④ 实测 Tensor `fill_holes()` 存在严重 C++ 内存破坏 Bug，将顶点坐标写坏至 `1e19 ~ 1e37`，且无法闭合底面大洞。
- **否决纯 `trimesh` 原生补洞**：不带 `networkx` 时 `split` 与 `fix_winding` 直接报错；带 `networkx` 时默认 `fill_holes(use_fan=False)` 仅修 3~4 边小洞（剩余 79~180 条边界边），开启 `use_fan=True` 则在 3 组用例上全部产生重复面与非流形边（`wt=False, out=False`）。
- **否决 `libigl`（补充评估）**：无内置补洞算子，依赖 `scipy` 带来 **+76.77 MB** 体积，且包内附带 `LICENSE.GPL` 存在合规排查成本。

---

## 5. 正式切片功能范围与交互设计建议

建议下一正式切片（如 `pack-28-mesh-repair`）按“**自动体检提示 + 非破坏性预览修复 + 修复前后对比人工确认**”的保守路线落地，严守文博随型包装“不静默篡改实物尺寸”的底线。

### 5.1 修复什么（In Scope）

1. **导入/选中自动拓扑体检（只读、不改模型）**：
   - 计算并展示：是否水密、破洞数量（简单闭合边界环数及最大洞边数）、孤立碎片数（及次大部件占比）、重复面数、退化面数、法线绕序一致性与外法线状态。
   - 健康模型仅显示“网格体检正常”徽标，不增加多余步骤；存在缺陷时在扫描面板高亮“修复网格”按钮。
2. **可勾选的 4 项保守修复算子（默认全部勾选，支持单项关闭）**：
   - **清理重复与退化面**：焊接 `1e-4 mm` 重合顶点，删除同序/反序重复面及零面积/重复顶点退化面。
   - **清理孤立浮空碎片**：按连通分量拆分，默认删除面数占比 `< 1%` 且最大包围盒边长 `< 20 mm` 的小碎块，或选择“仅保留最大主体”。若检测到次大连通分量面数占比 `≥ 5%`（疑似带盖/独立底座的分体器物），**默认不自动删除**并弹窗高亮提示人工决定。
   - **统一法线朝向**：基于连通邻接做 BFS 绕序统一（正式实现建议用纯 NumPy/deque BFS 替代 `trimesh` 内部 NetworkX 循环，将 10 万面耗时压至 ~1.3 s），闭合主体按有符号体积 `> 0` 校正为统一朝外。
   - **保守补洞（Liepa 最小面积 DP）**：仅对**简单闭合边界环**、边数 `≤ max_hole_edges`（默认 `256` 边，可调范围 `16~512`）且边界直径 `≤` 模型最大边 `65%` 的洞口执行补洞；若存在超大单洞（如疑似开放式碗口/瓶口），在预览页显式列出每个洞口的高度位置（底面/侧面/顶面）与边数，支持**单洞取消勾选（跳过封口）**或关闭“封闭顶面开口”选项。

### 5.2 不修什么（Out of Scope，明确边界与降级提示）

1. **不做全局重网格、泊松重建或表面平滑**：避免改变文物尺寸精度或抹平真实局部特征（耳饰、足圈、纹饰）。
2. **不自动强修超大缺失与复杂非流形捏合洞**：边界边数超过阈值、存在 8 字形捏合非流形边界顶点、或内部严重自交缠绕的区域，仅完成清理/去碎片/法线统一，如实报告“剩余 X 条边界边未自动封闭，建议在 Revo Scan 补扫或专业软件修补”。
3. **不做点云建网**：继续沿用现有 `POINT_CLOUD_UNSUPPORTED` 提示，引导先在 Revo Scan 完成建网。
4. **不静默覆盖原始扫描文件**：原始 STL/OBJ/PLY 永久只读保留；已定稿任务继续锁定只读。

### 5.3 修复前后对比与人工确认流程设计

1. **两阶段执行（预览草案 → 人工确认落盘）**：
   - **阶段 A（`preview_repair_scan_model`）**：侧车在内存中执行修复，将结果写入临时预览缓存或直接返回预览三角缓冲，**不写数据库、不替换任务当前激活模型**。
   - **阶段 B（`apply_repair_scan_model`）**：用户核对确认后，将修复后的二进制 STL（统一 mm）写入任务扫描目录（如 `<stem>_repaired_v<n>.stl`），作为 `task_scan_models` 的一条**新版本记录**（关联 `source_model_id` 并保存 `repair_summary_json`），自动切换为激活版本并写入 `task_audit_logs`；用户可随时在版本列表中回退到原始未修复版本。
2. **对比面板与人工确认门槛**：
   - **量化对比表（全量 mm）**：修复前 vs 修复后的顶点数、面数、包围盒（长 × 宽 × 高 mm 及逐轴偏差 ΔX/ΔY/ΔZ mm）、水密状态、破洞数/剩余边界边、碎片数、重复/退化面数、法线状态、体积变化（%）。
   - **3D 视口切换**：支持在 `ScanModel3DViewer` 中一键切换「修复前 / 修复后」，并用醒目着色高亮新补洞面片（便于一眼确认是否误封碗口/器口）与待删除碎片（便于确认是否误删分体附件）。
   - **风险拦截与强制确认**：
     - 若修复后仍有未闭合边界边（`boundary_edges > 0`），标注黄色提示“部分大洞/复杂边界未自动封闭，仍可保存清理后的版本”。
     - 若去碎片导致包围盒变化 `> 5 mm` 或补洞导致体积变化 `> 5%`，在确认按钮前展示显式复选框（如“我已核对修复前后 3D 预览，确认未误删器物主体且未误封真实开口”），防止盲点通过。
   - **与摆正（`mesh_pose`）和切片（`mesh_slice`）的衔接**：若任务已有已确认摆正角度，修复在原始坐标系执行并在确认保存时沿用已有 `pose_rotation_*_deg`（若底面因去碎片/补洞发生变化，提示操作员复核一次摆正与切片）。

---

## 6. 正式切片预计改动文件清单

以下是正式落地 `pack-28-mesh-repair` 时预计涉及的改动文件（**本选型切片未改动以下任何正式文件**）：

### Python 侧车（`sidecar/`）
- `sidecar/pyproject.toml`、`sidecar/uv.lock`：锁定添加 `trimesh==5.2.6`、`networkx==3.7`。
- `sidecar/packstudio_sidecar/mesh_repair.py`（新增）：拓扑体检 `inspect_mesh_health`、保守修复流水线 `repair_scan_mesh`（重复/退化面清理、连通分量去碎片、纯 NumPy/deque BFS 绕序与外法线统一、Liepa 最小面积 DP 补洞及洞口清单/新补面片索引输出）。
- `sidecar/packstudio_sidecar/scan_model.py`：在 `inspect_scan_model` 中可选挂载轻量 `mesh_health` 摘要（保持向后兼容）。
- `sidecar/packstudio_sidecar/server.py`：注册 JSON-RPC 方法 `inspect_scan_mesh_health`、`preview_repair_scan_model`、`repair_scan_mesh_to_file`。
- `sidecar/tests/test_mesh_repair.py`（新增）：覆盖瓶体/异形摆件破洞、碎片、法线翻转、重复/退化面、开放碗口保护、分体部件保护与下游 `mesh_slice` 闭环单测。

### Rust 桌面壳与 SQLite（`src-tauri/`）
- `src-tauri/migrations/0020_scan_model_repair.sql`（新增）：在 `task_scan_models` 增补可追溯元数据字段（`parent_model_id`、`repair_summary_json`、`is_repaired`、`repaired_at`）。
- `src-tauri/src/scan_models_db.rs`：扩展 `TaskScanModel` 结构与新版本保存/审计写入逻辑。
- `src-tauri/src/scan_commands.rs`、`src-tauri/src/lib.rs`：新增 Tauri 命令 `inspect_scan_model_health`、`preview_repair_scan_model`、`apply_repair_scan_model`（含已定稿锁定校验与非破坏性新版本写入）。
- `scripts/prepare_sidecar_bundle.py`：在 `_smoke_test_bundle` 的 import 校验中补充 `trimesh, networkx`。

### 前端界面（`src/`）
- `src/lib/scanTauri.ts`：新增体检、修复预览、确认应用的类型定义与 invoke 封装。
- `src/components/ScanMeshRepairModal.vue`（新增，或内嵌抽屉）：修复参数勾选、修复前后量化对比表（mm）、风险确认复选框。
- `src/components/ScanModel3DViewer.vue`：支持修复前/后预览切换与新补洞面片/待删碎片高亮着色。
- `src/components/TaskScanModelPanel.vue`：接入网格体检徽标、“修复网格”入口及确认保存后刷新模型版本与摆正复核提示。

### 文档与依赖清单
- `README.md`：按仓库规则同步维护新增锁定依赖（`trimesh`、`networkx`）与版本说明。

---

## 7. 原型复现方式

所有原型脚本位于 `docs/spike/`，均可在隔离虚拟环境中复现本报告全部数字（不污染 `sidecar/.venv`）：

```bash
# 1. 生成 3 组干净真值与合成破损 STL（单位 mm）
python3 docs/spike/generate_defective_meshes.py --out-dir /tmp/pack27_spike_meshes

# 2. 在目标候选的隔离环境中运行评测（支持 trimesh_default / trimesh_fan / trimesh_dp /
#    pymeshlab / pymeshfix / open3d_tensor / open3d_legacy / libigl）
/path/to/venv/bin/python docs/spike/benchmark_candidates.py \
  --candidate trimesh_dp \
  --manifest /tmp/pack27_spike_meshes/manifest.json
```
