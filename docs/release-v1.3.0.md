# PackStudio 1.3.0 发版说明

1.3.0 在 1.2.0 基础上，完成扫描模型网格修复的技术选型与产品落地（非破坏式预览确认/撤销与姿态感知器口保护），并统一「三维扫描 / 拍照取型」双模式的总体 3D 预览体验（补齐扫描模式真实模型叠加内衬的总体预览、爆炸视图、体素聚类抽稀预览及未摆正器口判定阈值对齐）。尺寸单位仍统一为毫米（mm）。

本说明只准备发版内容。`v1.3.0` tag 由人工在合并之后打，打 tag 才会让 CI 做版本校验并上传安装包。本次变更不打 tag。

## 版本

五处清单同为 `1.3.0`：

- `package.json`
- `src-tauri/tauri.conf.json`
- `src-tauri/Cargo.toml`
- `sidecar/pyproject.toml`
- `sidecar/packstudio_sidecar/__init__.py`

合并前在仓库根目录执行：

```bash
python3 scripts/check_versions.py
```

应打印 `OK: All 5 manifests match SemVer 1.3.0`。打 tag 时 CI 还会核对 tag 名是否为 `v1.3.0`。

## 1.3.0 新增与优化（1.2.0 之后三个切片）

- **pack-27：网格修复选型验证（[docs/mesh-repair-spike.md](mesh-repair-spike.md)）。**
  - 在独立隔离环境中对 `trimesh 5.2.6 + networkx 3.7`（叠加纯 NumPy Liepa 2003 最小面积动态规划 DP 补洞）、`PyMeshLab 2025.7.post1`、`pymeshfix 0.18.1`、`Open3D 0.20.0 / 0.19.0` 及 `libigl 2.6.3` 进行五维实测（补洞能力、清理/法线能力、许可证合规、随包体积与动态库分发、Python 3.13.17 + NumPy 2.5.5 兼容性），并另筛除 `VTK/PyVista` 与 `MeshLib`。
  - 确定推荐方案为 **`trimesh 5.2.6 + networkx 3.7` + 纯 NumPy Liepa (2003) DP 边界环补洞**：MIT + BSD-3-Clause 协议兼容 `PolyForm Noncommercial License 1.0.0` 及后续商业授权通道（排除 GPL-3.0/AGPL-3.0 的 `PyMeshLab` / `pymeshfix`）；纯 Python 零外部动态库（排除硬链接 Homebrew `libusb` 的 Open3D 0.20.0 及体积过重的 Qt5/VTK 栈）；压缩 wheel 仅 **2.77 MB**、裁剪后解压增量仅 **+6.05 MB**。
  - 3 组合成破损模型（`bottle_std`、`ornament_irregular` 含非凸 L 形洞、`bottle_dense` 32,768 面）修复后全部 100% 水密、包围盒偏差 `0.00 mm`、重复/退化面清零；10 万面压测（`bottle_100k`，99,574 面）耗时 `2,911.7 ms` 全水密。
- **pack-28：扫描模型网格修复（预览确认 / 撤销 / 器口保护）。**
  - 引入锁定依赖 `trimesh==5.2.6`、`networkx==3.7`，补充随包第三方许可证声明（[THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md)），同步更新 `scripts/prepare_sidecar_bundle.py`。
  - 新增本地迁移 `0020_scan_model_repair.sql`（数据库架构升级至 **`v20`**），记录修复标识、父模型血缘、修复摘要 JSON 与时间戳；**原始扫描模型文件永不改写**，修复结果保存为关联原始模型的新版本记录，支持撤销/切回原始版本，并附带删除守卫与侧车超时处理。
  - 覆盖拓扑体检与保守非破坏式修复：重复面与零面积退化面清理、基于精确表面到三角面距离的浮空碎片过滤（保护如盖/座等分体器物）、法线绕序统一、Liepa (2003) 最小面积 DP 边界环补洞。
  - **预览确认与选项作废机制**：修复仅先生成预览与体检报告，**选项变更自动作废旧预览**，须人工确认后才落库为新版本。
  - **补洞后验回滚**：每次补洞后执行拓扑后验校验，若引入新增非流形边、重复面或自交，则自动回滚该洞并标注跳过。
  - **姿态感知器口保护**：已摆正模型（`has_confirmed_pose=True`）在确认姿态坐标系下判定顶/底/侧面与开放器口，底面转盘孔豁免直径比上限；未摆正模型（`has_confirmed_pose=False`）不信任原始 Z 轴，不豁免底孔上限，按旋转不变保守口径保护疑似器口，并在报告中显式提示「未摆正，器口保护按保守口径」。
- **pack-29：双模式总体预览统一与优化（含爆炸视图、抽稀预览、器口阈值对齐）。**
  - 抽离共享组件 `src/components/Overall3DPreview.vue`，统一「三维扫描 / 拍照取型」双模式的总体 3D 预览：扫描模式补齐真实扫描模型（按已摆正姿态或当前导入方向）叠加各层 EPE 内衬的总体预览；拍照模式复用同一组件展示近似视觉外壳叠加各层内衬（仍明确标注「近似模型 / 非测量级」）。
  - 支持 **爆炸视图**（拉开滑杆逐层检查包覆与内衬形状）、**按层隔离** 与 2D 切片预览 / 3D 总体预览层选中联动。
  - **预览抽稀优化**：高密网格在服务端采用体素聚类抽稀（`voxel_clustering`），并以排序 `uint32` 三元组的 12 字节视图去重，消除 `int64` 溢出风险；极端不均网格回退 `stride_fallback` 时返回明确告警并在预览界面显式提示（`STRIDE_FALLBACK_DECIMATION_WARNING`），杜绝静默回退（原始模型文件与分层切片精度不受影响）。客户端渲染预览三角形预算为 `80,000`。
  - **未摆正器口保护阈值对齐**：将未摆正状态下疑似器口直径比阈值由 `68%` 对齐至已摆正口径的 **`30%`**（`UNPOSED_MOUTH_PERP_DIAM_RATIO_MIN = OPEN_MOUTH_MIN_XY_DIAMETER_RATIO`），并新增近口沿/颈部 flare 检测（向内 `1.5%..12%`、`UNPOSED_MOUTH_RIM_FLARE_MIN = 0.97`），覆盖梅瓶（约 42%）、直颈罐（约 45%）等中等口径开口器物，同时避免误伤向外放宽的底面转盘孔。
  - 同步移除 E2E 中依赖具体硬件性能的耗时硬断言，避免不同 CI 跑机误报。

## 已知限制与待完成验收

以下限制与未完成验收项在 1.3.0 成立，使用和验收时按此理解，不要当成已完成或已验证的能力。

- **异形摆件真实链（修复 → 摆正 → 分层 → 排版 → 作业单）尚未完整验收。** 本版本的网格修复、摆正、分层切片、双模式总体预览与输出流程已通过 Python 单元测试、Rust 集成测试与 Playwright 自动化回归（基于合成/测试模型），但**使用真实异形摆件扫描文件从修复、摆正、分层、排版到作业单输出的真实链路人工验收尚未完成**，不得视为已验证。真实异形摆件实测完成后另行补充验收记录。
- **macOS 未签名 / 未公证。** 当前仓库与 GitHub Actions 尚未配置 Apple Developer ID Application 证书、组织账号凭据及公证密钥，CI 产出的 macOS `.dmg` 为未签名/未公证构建。本次发版核查仅检查现状，未伪造或写入任何密钥。首次在 macOS 上打开请先核对 `SHA256SUMS-macos.txt` 校验哈希，再按下方「macOS Gatekeeper 放行办法」手动打开。
- **材料未定版。** 内置 `EPE-DEFAULT` 仍是未定版占位档案。现场材料若仍为「未定版」，定稿会被拦截；只有改绑「在用」材料，或勾选强制通过并写下理由，才能定稿。强制通过会记入审计。
- **服务端未接。** 没有账号、没有远程任务同步、没有中央材料库。更新通道只预留配置位，1.3.0 不从服务器下发升级包。数据仍在本机 SQLite 与照片目录中。
- **扫描仪直连与全局去噪/重建未做。** 扫描仪未直接接入应用，模型仍通过 Revo Scan 等扫描软件导出文件或监听导出目录进入；网格修复目前聚焦保守拓扑修复与闭合洞补洞，不包含全局去噪、表面重建或重网格。

## 安装与 macOS Gatekeeper 放行办法

安装包在合并后由人工打 `v1.3.0` tag 生成，不在这次准备里产出。Release 预期仅包含以下 **5 件 `1.3.0` 资产**（不含任何旧版本混入）：

- `PackStudio_1.3.0_aarch64.dmg`（macOS Apple Silicon，当前目标平台）
- `PackStudio_1.3.0_x64_zh-CN.msi`（Windows x64 MSI）
- `PackStudio_1.3.0_x64-setup.exe`（Windows x64 NSIS）
- `SHA256SUMS-macos.txt`
- `SHA256SUMS-windows.txt`

安装包内带独立 Python 侧车，目标机器不需要单独安装 Python 或 Node.js。安装前请务必核对 `SHA256SUMS-*.txt` 文件哈希。

### macOS Gatekeeper 放行办法（未签名构建）

因当前 macOS 安装包未经过 Apple Developer ID 签名与公证，首次打开时 Gatekeeper 可能会拦截并提示“无法验证开发者”或“已损坏/无法打开”。确认 `.dmg` 来自受信任的官方 Release 且通过 `SHA256SUMS-macos.txt` 校验后，可按以下任一方式放行：

1. **图形界面放行（推荐）**：
   - 将 `PackStudio.app` 拖入 `/Applications`（应用程序）目录；
   - 在 Finder 中 **右键（或 Control-点击）** `PackStudio.app` → 选择 **「打开」**，在弹窗中点击 **「仍要打开 / 打开」**；
   - 若系统提示被阻止且无直接打开按钮，前往 **「系统设置 → 隐私与安全性」**，下滑找到被拦截的 PackStudio 提示，点击 **「仍要打开」** 并输入本机管理员密码。
2. **终端移除隔离属性（仅当提示“已损坏”时）**：
   ```bash
   xattr -dr com.apple.quarantine /Applications/PackStudio.app
   ```
   完成后再从应用程序目录正常双击启动。

### 从源码启动与本地打包

```bash
npm ci
(cd sidecar && uv sync --frozen)
source "$HOME/.cargo/env"
npm run tauri dev
```

本地打包：

```bash
npm run tauri build -- --bundles dmg,app
```

Windows 上使用 `msi,nsis`。

## 数据备份

安装或升级之前，先在 **设置与关于** 做一次 **一键立即备份**，或把数据库文件（`packstudio.db` 及其 WAL）与照片目录、试装照片目录、扫描模型目录复制到别的磁盘。1.3.0 新增迁移 `0020_scan_model_repair.sql`（数据库架构升级至 `v20`），升级时会按既有顺序事务迁移自动补齐修复元数据与版本血缘字段。

1.3.0 不迁移远程数据，升级不会自动把旧库传到别处。恢复时使用应用内恢复：先校验，确认对比，再写入；写入前会在 `pre_restore_backups/` 留当前数据的安全副本。自动备份默认保留 7 份，只清理过期的自动备份，不删除手动备份。

清掉演示数据不会代替备份。清除只删除带演示记号的记录和 `ps-demo-*.png`。真实任务请用备份保护，不要靠清除按钮。

## 许可协议

本项目采用 [PolyForm Noncommercial License 1.0.0](../LICENSE) 协议发布：**仅限非商业用途使用，禁止任何形式的商业使用；如需用于商业用途，请另行联系作者获取商业授权。** 随包分发的第三方开源组件许可证声明见 [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md)。
