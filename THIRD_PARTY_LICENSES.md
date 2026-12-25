# Third-Party Licenses & Notices (PackStudio)

> **关于本文件**：本文件披露 **PackStudio**（Red Phoenix 文物随型包装设计工具）全栈分发的第三方软件、运行时库与可再分发组件许可证信息。
>
> PackStudio 自身源代码与衍生资产采用 **[PolyForm Noncommercial License 1.0.0](./LICENSE)** 发布（仅限非商业用途）。**随 PackStudio 安装包分发的第三方组件并不全部采用宽松开源许可**：除宽松开源组件外，当前安装包还包含 **弱著佐权（Weak Copyleft）组件**（FFmpeg `LGPL-2.1-or-later`、Rust `option-ext` `MPL-2.0`）、**专有二进制条款组件**（x86/x86_64 平台的 Intel IPP ICV `Intel Simplified Software License`）、**带运行时例外的编译运行库**（NumPy 随附 `libgfortran` `GPL-3.0-or-later WITH GCC-exception-3.1`）以及 **Windows 专有可再分发引导程序**（Microsoft Edge WebView2 Bootstrapper）。
>
> 各第三方组件始终仅受其各自上游许可协议约束。**PackStudio 的 PolyForm Noncommercial License 1.0.0 条款仅适用于 PackStudio 自身代码，不改变、不覆盖、亦不限制收件人依据相应第三方开源许可所享有的法定与约定权利。**

---

## 随包分发许可文本索引

通过 `scripts/prepare_sidecar_bundle.py` 构建安装包时，以下许可与声明文件会完整随安装包一同分发（位于安装包内 `sidecar-runtime/` 目录下，与仓库根目录路径一一对应）：

| 文件路径（仓库 / 安装包 `sidecar-runtime/` 内） | 用途与覆盖范围 |
| --- | --- |
| [`LICENSE`](./LICENSE) | PackStudio 自身许可协议（PolyForm Noncommercial License 1.0.0） |
| [`THIRD_PARTY_LICENSES.md`](./THIRD_PARTY_LICENSES.md) | 本第三方许可与合规归属总表 |
| [`LICENSES/LGPL-2.1-or-later.txt`](./LICENSES/LGPL-2.1-or-later.txt) | **GNU Lesser General Public License v2.1 完整官方文本**（适用于随 `opencv-python-headless` 捆绑的 FFmpeg 动态库） |
| [`LICENSES/MPL-2.0.txt`](./LICENSES/MPL-2.0.txt) | **Mozilla Public License 2.0 完整官方文本**（适用于静态链接的 Rust crate `option-ext 0.2.0`） |
| [`LICENSES/Intel-Simplified-Software-License.txt`](./LICENSES/Intel-Simplified-Software-License.txt) | **Intel Simplified Software License (Version October 2022) 完整官方文本**（适用于 x86/x86_64 `opencv-python-headless` 静态链接的 Intel IPP ICV） |
| [`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt) | Apache License 2.0 完整官方文本（OpenCV、`@tauri-apps/api`、`tao`、`dpi` 及双许可 Rust crates 等） |
| [`LICENSES/MIT.txt`](./LICENSES/MIT.txt) | MIT License 文本（Vue、Three.js、ezdxf、trimesh、fontTools、pyparsing、`rusqlite` 及 MIT/双许可 crates） |
| [`LICENSES/BSD-2-Clause.txt`](./LICENSES/BSD-2-Clause.txt) | BSD 2-Clause License 文本（`entities` 等） |
| [`LICENSES/BSD-3-Clause.txt`](./LICENSES/BSD-3-Clause.txt) | BSD 3-Clause License 文本（NumPy、OpenBLAS、NetworkX、`source-map-js`、`brotli` 等） |
| [`LICENSES/ISC.txt`](./LICENSES/ISC.txt) | ISC License 文本（`picocolors` 等） |
| [`LICENSES/Zlib.txt`](./LICENSES/Zlib.txt) | zlib License 文本（`foldhash`、NumPy/OpenCV 随附 zlib 组件等） |
| [`LICENSES/Unicode-3.0.txt`](./LICENSES/Unicode-3.0.txt) | Unicode License v3 完整官方文本（含 ICU4X / IBM 版权归属声明） |
| [`LICENSES/PSF-2.0.txt`](./LICENSES/PSF-2.0.txt) | Python Software Foundation License v2 完整官方文本（独立 CPython `3.13.17`、`typing-extensions`） |
| [`LICENSES/GPL-3.0-or-later-WITH-GCC-exception-3.1.txt`](./LICENSES/GPL-3.0-or-later-WITH-GCC-exception-3.1.txt) | GNU GPL v3.0 与 GCC Runtime Library Exception 3.1 完整官方文本（NumPy 随附 `libgfortran`） |
| `site-packages/cv2/LICENSE-3RD-PARTY.txt`（随安装包分发） | `opencv-python-headless==5.1.0.95` 上游完整第三方许可合集（含 OpenCV、FFmpeg、Intel IPP ICV 及全部编解码/图像库） |
| `site-packages/numpy-2.5.5.dist-info/licenses/LICENSE.txt`（随安装包分发） | `numpy==2.5.5` 上游完整许可与 OpenBLAS / LAPACK / libgfortran 声明 |
| `python/lib/python3.13/LICENSE.txt` 或 `python/LICENSE.txt`（随安装包分发） | 随包独立 CPython `3.13.17` 上游完整许可文本 |

---

## 第一部分：重点合规与弱著佐权 / 特殊条款组件声明

### 1.1 FFmpeg 动态库（`LGPL-2.1-or-later`，随 `opencv-python-headless==5.1.0.95` 捆绑）

- **随包状态声明**：PackStudio 在其自包含 Python 侧车运行时（`sidecar-runtime/`）中捆绑了预编译包 `opencv-python-headless==5.1.0.95`，该预编译 wheel 随包包含 **FFmpeg** 动态链接库：
  - **macOS (`arm64` / `x86_64`)**：`site-packages/cv2/.dylibs/libavcodec.63.1.102.dylib`、`libavdevice.63.1.102.dylib`、`libavfilter.12.1.102.dylib`、`libavformat.63.1.102.dylib`、`libavutil.61.1.102.dylib`、`libswresample.7.1.102.dylib`、`libswscale.10.1.102.dylib`（实测 `arm64` wheel 嵌入版本字符串：`FFmpeg version 9.0.2`）。
  - **Windows (`win_amd64`)**：`site-packages/cv2/opencv_videoio_ffmpeg*_64.dll`（由上游 `opencv-python-headless==5.1.0.95` wheel 动态加载）。
- **许可证**：GNU Lesser General Public License, Version 2.1 or later（**`LGPL-2.1-or-later`**）。
- **完整官方许可文本**：完整未删改的 GNU LGPL v2.1 官方许可文本随本仓库及安装包一同分发，见 **[`LICENSES/LGPL-2.1-or-later.txt`](./LICENSES/LGPL-2.1-or-later.txt)**（安装包内路径：`sidecar-runtime/LICENSES/LGPL-2.1-or-later.txt`，同时亦保留于 `sidecar-runtime/site-packages/cv2/LICENSE-3RD-PARTY.txt`）。
- **权利不限制声明（PolyForm 与 LGPL-2.1 边界澄清）**：
  > **PackStudio 的 PolyForm Noncommercial License 1.0.0 非商业限制仅适用于 PackStudio 自身代码，不及于也不限制收件人对随包 FFmpeg 动态库行使完整的 GNU LGPL-2.1-or-later 权利。** 收件人可依据 LGPL-2.1-or-later 自由使用、复制、修改、重新编译并替换随包分发的 FFmpeg 动态库（通过替换 `sidecar-runtime/site-packages/cv2/` 中对应的共享库文件），并享有 LGPL-2.1 第 6 条规定的、为调试对 FFmpeg 所作修改而进行的反向工程权利。
  >
  > *English notice*: PackStudio's PolyForm Noncommercial License 1.0.0 noncommercial restriction applies exclusively to PackStudio's own code and does **not** extend to or restrict any recipient's rights under the GNU LGPL-2.1-or-later with respect to the bundled FFmpeg dynamic libraries, including the rights to use, modify, rebuild, relink/replace the shared libraries, and reverse engineer for debugging modifications to the library as permitted by LGPL-2.1 Section 6.
- **对应源代码获取方式与至少 3 年有效书面要约（LGPL-2.1 §6）**：
  1. **上游官方源码地址**：
     - FFmpeg 官方发布归档：<https://ffmpeg.org/releases/> 与 <https://ffmpeg.org/download.html>（macOS wheel 实测对应上游版本 `FFmpeg 9.0.2`；各平台完整构建信息可通过随包 Python 执行 `import cv2; print(cv2.getBuildInformation())` 查看）
     - FFmpeg Git 源码仓库：<https://git.ffmpeg.org/ffmpeg.git>
     - 上游 `opencv-python` 与 `opencv_3rdparty` 构建脚本及 FFmpeg 构建配置：<https://github.com/opencv/opencv-python>、<https://github.com/opencv/opencv_3rdparty>
  2. **书面源代码获取要约（Written Offer, LGPL-2.1 §6(b)）**：
     - 本声明构成依据 GNU LGPL v2.1 第 6(b) 条作出的书面要约，自对应 PackStudio 二进制版本分发之日起**至少三（3）年内持续有效**（若 PackStudio 为该版本提供技术支持或更新的期限更长，则以较长者为准）。
     - 任何收到 PackStudio 二进制分发包的收件人，均可在有效期内通过 PackStudio 官方仓库 Issue（<https://github.com/fuckfair/red-phoenix-packstudio/issues>）向项目维护者（Red Phoenix）提出书面请求，以不超过实际物理分发介质成本的费用（或通过电子下载免费）获取该发布包所捆绑 FFmpeg 动态库对应的完整机器可读源代码及上游构建配置说明。

---

### 1.2 Intel(R) IPP ICV（`Intel Simplified Software License`，仅适用于 x86 / x86_64 与 Windows 平台 `opencv-python-headless`）

- **适用范围**：上游 `opencv-python-headless==5.1.0.95` 在 **x86 与 x86_64 架构**（包括 **Windows `win_amd64`** 与 **macOS `x86_64`**）预编译 wheel 中静态链接了 **Intel(R) Integrated Performance Primitives (Intel(R) IPP) ICV**（`Intel(R) Integrated Performance Primitives 2021 Update 10`）。macOS `arm64`（Apple Silicon）预编译 wheel 不包含 Intel IPP ICV。
- **版权声明**：`Intel(R) Integrated Performance Primitives (Intel(R) IPP) : Copyright (C) 1997 Intel Corporation`
- **许可证**：**Intel Simplified Software License (Version October 2022)**（源自上游 `site-packages/cv2/LICENSE-3RD-PARTY.txt` Intel(R) IPP ICV 条目 / 第 36 条分隔段 §36）。
- **关键限制摘要**：仅允许以二进制形式未经修改地使用与再分发；禁止反向工程、反编译、反汇编或修改该库及其运行行为；未经事先书面许可不得使用 Intel 或其供应商名称进行背书推广；再分发时必须在软件及随附文档/材料中保留下方完整版权声明与使用条款。
- **完整许可文本**：同步打包于 **[`LICENSES/Intel-Simplified-Software-License.txt`](./LICENSES/Intel-Simplified-Software-License.txt)**（安装包内路径：`sidecar-runtime/LICENSES/Intel-Simplified-Software-License.txt`），完整官方条款如下：

```text
Intel(R) Integrated Performance Primitives 2021 Update 10

Intel Simplified Software License (Version October 2022)

Intel(R) Integrated Performance Primitives (Intel(R) IPP) : Copyright (C) 1997 Intel Corporation

Use and Redistribution. You may use and redistribute the software, which is
provided in binary form only, (the "Software"), without modification,
provided the following conditions are met:

* Redistributions must reproduce the above copyright notice and these
  terms of use in the Software and in the documentation and/or other materials
  provided with the distribution.
* Neither the name of Intel nor the names of its suppliers may be used to
  endorse or promote products derived from this Software without specific
  prior written permission.
* No reverse engineering, decompilation, or disassembly of the Software is
  permitted, nor any modification or alteration of the Software or its operation
  at any time, including during execution.

No other licenses. Except as provided in the preceding section, Intel grants no
licenses or other rights by implication, estoppel or otherwise to, patent,
copyright, trademark, trade name, service mark or other intellectual property
licenses or rights of Intel.

Third party software.  "Third Party Software" means the files (if any) listed
in the "third-party-software.txt" or other similarly-named text file that may
be included with the Software. Third Party Software, even if included with the
distribution of the Software, may be governed by separate license terms, including
without limitation, third party license terms, open source software notices and
terms, and/or other Intel software license terms. These separate license terms
solely govern Your use of the Third Party Software.

DISCLAIMER. THIS SOFTWARE IS PROVIDED "AS IS" AND ANY EXPRESS OR IMPLIED
WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, AND NON-INFRINGEMENT ARE
DISCLAIMED. THIS SOFTWARE IS NOT INTENDED FOR USE IN SYSTEMS OR APPLICATIONS
WHERE FAILURE OF THE SOFTWARE MAY CAUSE PERSONAL INJURY OR DEATH AND YOU AGREE
THAT YOU ARE FULLY RESPONSIBLE FOR ANY CLAIMS, COSTS, DAMAGES, EXPENSES, AND
ATTORNEYS' FEES ARISING OUT OF ANY SUCH USE, EVEN IF ANY CLAIM ALLEGES THAT
INTEL WAS NEGLIGENT REGARDING THE DESIGN OR MANUFACTURE OF THE SOFTWARE.

LIMITATION OF LIABILITY. IN NO EVENT WILL INTEL BE LIABLE FOR ANY DIRECT,
INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE
OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF
ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

No support. Intel may make changes to the Software, at any time without notice,
and is not obligated to support, update or provide training for the Software.

Termination. Your right to use the Software is terminated in the event of your
breach of this license.

Feedback. Should you provide Intel with comments, modifications, corrections,
enhancements or other input ("Feedback") related to the Software, Intel will be
free to use, disclose, reproduce, license or otherwise distribute or exploit the
Feedback in its sole discretion without any obligations or restrictions of any
kind, including without limitation, intellectual property rights or licensing
obligations.

Compliance with laws. You agree to comply with all relevant laws and regulations
governing your use, transfer, import or export (or prohibition thereof) of the
Software.

Governing law. All disputes will be governed by the laws of the United States of
America and the State of Delaware without reference to conflict of law
principles and subject to the exclusive jurisdiction of the state or federal
courts sitting in the State of Delaware, and each party agrees that it submits
to the personal jurisdiction and venue of those courts and waives any
objections. THE UNITED NATIONS CONVENTION ON CONTRACTS FOR THE INTERNATIONAL
SALE OF GOODS (1980) IS SPECIFICALLY EXCLUDED AND WILL NOT APPLY TO THE SOFTWARE.
```

---

### 1.3 Rust 运行时 Crate `option-ext 0.2.0`（`MPL-2.0`）

- **随包状态与静态链接路径**：PackStudio 桌面端二进制（macOS 与 Windows 平台）静态链接了 Rust crate **`option-ext 0.2.0`**（作者：Simon Ochsenreither `<simon@ochsenreither.de>`），依赖链经 `src-tauri/Cargo.lock` 与 `cargo tree` 实证如下：
  - `packstudio 1.3.0` → `tauri 2.13.0` / `tauri-runtime-wry 2.13.0` → `wry 0.58.2` → `dirs 7.0.0` → `dirs-sys 0.5.0` → **`option-ext 0.2.0`**
  - `packstudio 1.3.0` → `tauri 2.13.0` → `dirs 7.0.0` → `dirs-sys 0.5.0` → **`option-ext 0.2.0`**
- **许可证**：Mozilla Public License Version 2.0（**`MPL-2.0`**）。
- **完整官方许可文本**：完整未删改的 MPL-2.0 官方文本随本仓库及安装包一同分发，见 **[`LICENSES/MPL-2.0.txt`](./LICENSES/MPL-2.0.txt)**（安装包内路径：`sidecar-runtime/LICENSES/MPL-2.0.txt`）。
- **修改说明**：PackStudio **未对 `option-ext 0.2.0` 的任何源代码文件作过修改**，直接使用上游 crates.io 发布的 `0.2.0` 版本。
- **源代码获取方式（MPL-2.0 §3.2）**：
  - crates.io 官方发布包：<https://crates.io/crates/option-ext/0.2.0>
  - 上游 GitHub 源代码仓库：<https://github.com/soc/option-ext>
- **权利说明**：PackStudio 自身的 PolyForm Noncommercial License 1.0.0 条款不限制收件人依据 MPL-2.0 对 `option-ext 0.2.0` 源代码文件所享有的权利。

---

### 1.4 Windows WebView2 Bootstrapper（微软可再分发引导程序）

- **随包状态**：PackStudio Windows 安装包（`.msi` 与 NSIS `.exe`）通过 `src-tauri/tauri.conf.json` 配置 `"webviewInstallMode": { "type": "embedBootstrapper" }`，在安装程序内嵌入了 **Microsoft Edge WebView2 Evergreen Bootstrapper**，用于在目标 Windows 系统尚未安装 WebView2 运行时自动引导安装。
- **许可与条款**：Microsoft Edge WebView2 Bootstrapper 及 WebView2 Runtime 为微软公司专有可再分发软件，并非开源软件，不受 PackStudio 的 PolyForm Noncommercial License 1.0.0 约束，而单独受微软官方 **Microsoft Software License Terms for Microsoft Edge WebView2** 及微软再分发许可条款约束（参见 <https://www.microsoft.com/en-us/edge/webview2> 与 <https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution>）。

---

## 第二部分：Python 侧车运行时依赖归属（`sidecar/uv.lock` + 独立 CPython）

PackStudio 打包脚本 `scripts/prepare_sidecar_bundle.py` 将独立 Python 解释器与全部锁定依赖组装进 `sidecar-runtime/`。以下全部版本号与许可证均核对自 `sidecar/uv.lock` 与安装后 `.dist-info/METADATA`。

### 2.1 随包独立 Python 解释器（`python-build-standalone`）

| 组件 | 锁定版本 | 许可证 | 来源与说明 |
| --- | --- | --- | --- |
| **CPython（via `python-build-standalone`）** | `3.13.17` | `PSF-2.0`（含标准库随附第三方组件许可） | 由 `uv` 托管的可重定位独立发行版（<https://github.com/astral-sh/python-build-standalone> / <https://www.python.org/>）。完整官方许可文本见 [`LICENSES/PSF-2.0.txt`](./LICENSES/PSF-2.0.txt) 及随包 `python/lib/python3.13/LICENSE.txt`（Windows 为 `python/LICENSE.txt`）。 |

### 2.2 Python 侧车第三方包总表（8 个运行时包）

| Package | Locked Version | License (Metadata / Actual) | Copyright / Author | Upstream Repository |
| --- | --- | --- | --- | --- |
| `ezdxf` | `1.4.5` | `MIT` | Copyright (c) 2020 Manfred Moitzi | <https://github.com/mozman/ezdxf> |
| `fonttools` | `4.69.1` | `MIT`（测试用字体见 `LICENSE.external`） | Copyright (c) 2017 Just van Rossum | <https://github.com/fonttools/fonttools> |
| `networkx` | `3.7` | `BSD-3-Clause` | Copyright (c) 2004-2026, NetworkX Developers (Aric Hagberg, Dan Schult, Pieter Swart) | <https://github.com/networkx/networkx> |
| `numpy` | `2.5.5` | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`（二进制 wheel 另含 OpenBLAS / LAPACK / `libgfortran`） | Copyright (c) 2005-2025, NumPy Developers (Travis E. Oliphant et al.) | <https://github.com/numpy/numpy> |
| `opencv-python-headless` | `5.1.0.95` | 封装脚本 `MIT`；OpenCV 5.1.0 核心 `Apache-2.0`；另含 FFmpeg `LGPL-2.1-or-later`、x86/x86_64 Intel IPP ICV 及多项三方编解码库 | Copyright (c) Olli-Pekka Heinisuo；OpenCV Team & Contributors | <https://github.com/opencv/opencv-python> |
| `pyparsing` | `3.3.3` | `MIT` | Copyright (c) 2003-2025 Paul McGuire | <https://github.com/pyparsing/pyparsing> |
| `trimesh` | `5.2.6` | `MIT` | Copyright (c) 2023 Michael Dawson-Haggerty | <https://github.com/mikedh/trimesh> |
| `typing-extensions` | `4.16.0` | `PSF-2.0` | Guido van Rossum, Jukka Lehtosalo, Łukasz Langa, Michael Lee & PSF | <https://github.com/python/typing_extensions> |

### 2.3 Python 关键包补充合规说明

1. **`numpy==2.5.5`（含 OpenBLAS / LAPACK 与 `GPL-3.0-or-later WITH GCC-exception-3.1` 说明）**：
   - NumPy 自身及内置子模块（`libdivide`、`pythoncapi-compat`、`highway`、`dragon4`、`x86-simd-sort`、`svml`、`pocketfft`、`lapack_lite`、`mt19937`/`pcg64`/`philox`/`sfc64`/`splitmix64`）采用 `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`（各子模块许可文件均完整保留于 `sidecar-runtime/site-packages/numpy-2.5.5.dist-info/licenses/`）。
   - NumPy 预编译二进制 wheel（含 `libscipy_openblas*`）另随附以下第三方底层库（详见上游 `site-packages/numpy-2.5.5.dist-info/licenses/LICENSE.txt`）：
     - **OpenBLAS**：`BSD-3-Clause`（Copyright (c) 2011-2014, The OpenBLAS Project，<https://github.com/OpenMathLib/OpenBLAS/>）
     - **LAPACK**：`BSD-3-Clause-Open-MPI`（Copyright (c) 1992-2013 The University of Tennessee and The University of Tennessee Research Foundation; University of California Berkeley; University of Colorado Denver）
     - **GCC Runtime Library `libgfortran`**：**`GPL-3.0-or-later WITH GCC-exception-3.1`**（Copyright (C) 2002-2017 Free Software Foundation, Inc.，<https://gcc.gnu.org/git/?p=gcc.git;a=tree;f=libgfortran>）。依据 **GCC Runtime Library Exception Version 3.1**（GPLv3 第 7 条附加许可），通过合格编译流程将 GCC 运行时库与独立模块链接形成的目标代码允许在独立模块自身许可下分发，不会触发 GPL 传染条款。完整官方文本见 [`LICENSES/GPL-3.0-or-later-WITH-GCC-exception-3.1.txt`](./LICENSES/GPL-3.0-or-later-WITH-GCC-exception-3.1.txt) 及随包 `numpy-2.5.5.dist-info/licenses/LICENSE.txt`。

2. **`opencv-python-headless==5.1.0.95`（OpenCV `Apache-2.0` 及全部捆绑三方组件）**：
   - `opencv-python-headless` 封装层为 **MIT License**（Copyright (c) Olli-Pekka Heinisuo，随包保留于 `site-packages/cv2/LICENSE.txt`）。
   - 内置 **OpenCV `5.1.0`** 核心库采用 **Apache License 2.0**（[`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt)）。
   - 随包捆绑的 **FFmpeg**（`LGPL-2.1-or-later`）与 x86/x86_64 平台 **Intel IPP ICV**（`Intel Simplified Software License`）已在本文 **第 1.1 节与第 1.2 节** 单独作重点合规披露。
   - 上游 wheel 另按平台静态或动态捆绑以下第三方开源组件（其完整版权与许可条款均原样保留于随包分发的 `sidecar-runtime/site-packages/cv2/LICENSE-3RD-PARTY.txt`）：
     - 图像与压缩编解码：`zlib`（Zlib）、`libjpeg-turbo`（IJG / BSD-3-Clause / Zlib）、`libpng`（libpng License）、`libtiff`（libtiff / BSD-like）、`libwebp` / `libwebpmux`（BSD-3-Clause）、`libopenjp2`（BSD-2-Clause）、`libspng`（BSD-2-Clause）、`libavif` / `aom` / `dav1d`（BSD-2-Clause）、`libvpx`（BSD-3-Clause）、`liblzma`（0BSD / Public Domain）
     - 协议与识别组件：`protobuf`（BSD-3-Clause）、`flatbuffers`（Apache-2.0）、`quirc`（ISC）、`KAZE` / `AKAZE`（BSD-2-Clause）、`MLAS`（MIT，Microsoft Corporation）、`Intel ITT`（BSD-3-Clause / GPL-2.0 dual）、`Vulkan headers`（Apache-2.0）
     - 平台特定捆绑组件：macOS 含 `OpenSSL`（`libcrypto` / `libssl`，Apache-2.0）、`libX11`/`libxcb`/`libXau`/`libXdmcp`（MIT/X11）、`Orbbec SDK`（arm64 macOS，MIT）；Windows 含 `CLapack`（BSD-3-Clause）。

3. **`fonttools==4.69.1`**：主库为 MIT License；其上游 `dist-info/licenses/LICENSE.external` 中列出的 SIL OFL-1.1 字体仅用于上游测试，PackStudio 打包时已通过 `_copy_site_packages` 裁剪 `tests/` 目录，未随包分发测试字体。

---

## 第三部分：前端生产依赖归属（`package-lock.json`）

以下清单逐项核对自 `package.json` 与 `package-lock.json` 中全部非 `dev` 依赖（共 **26** 个包，覆盖运行时打包至 `dist/` 的 `vue`、`three`、`@tauri-apps/api` 及全部生产传递依赖）。对应标准许可文本见 [`LICENSES/MIT.txt`](./LICENSES/MIT.txt)、[`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt)、[`LICENSES/BSD-2-Clause.txt`](./LICENSES/BSD-2-Clause.txt)、[`LICENSES/BSD-3-Clause.txt`](./LICENSES/BSD-3-Clause.txt)、[`LICENSES/ISC.txt`](./LICENSES/ISC.txt)。

| Package | Locked Version | License | Copyright Notice | Packaging Scope | Repository |
| --- | --- | --- | --- | --- | --- |
| `@babel/helper-string-parser` | `7.29.17` | `MIT` | Copyright (c) 2014-present Sebastian McKenzie and other contributors | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/babel/babel |
| `@babel/helper-validator-identifier` | `7.29.17` | `MIT` | Copyright (c) 2014-present Sebastian McKenzie and other contributors | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/babel/babel |
| `@babel/parser` | `7.29.18` | `MIT` | Copyright (C) 2012-2014 by various contributors (see AUTHORS) | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/babel/babel |
| `@babel/types` | `7.29.18` | `MIT` | Copyright (c) 2014-present Sebastian McKenzie and other contributors | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/babel/babel |
| `@jridgewell/sourcemap-codec` | `1.6.0` | `MIT` | Copyright 2024 Justin Ridgewell <justin@ridgewell.name> | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/jridgewell/sourcemaps |
| `@tauri-apps/api` | `2.13.0` | `Apache-2.0 OR MIT` | Copyright (c) 2017 - Present Tauri Apps Contributors | 运行时打包至前端 dist | https://github.com/tauri-apps/tauri |
| `@vue/compiler-core` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/vuejs/core |
| `@vue/compiler-dom` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/vuejs/core |
| `@vue/compiler-sfc` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/vuejs/core |
| `@vue/compiler-ssr` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/vuejs/core |
| `@vue/reactivity` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | 运行时打包至前端 dist | https://github.com/vuejs/core |
| `@vue/runtime-core` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | 运行时打包至前端 dist | https://github.com/vuejs/core |
| `@vue/runtime-dom` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | 运行时打包至前端 dist | https://github.com/vuejs/core |
| `@vue/server-renderer` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/vuejs/core |
| `@vue/shared` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | 运行时打包至前端 dist | https://github.com/vuejs/core |
| `csstype` | `3.2.4` | `MIT` | Copyright (c) 2017-2018 Fredrik Nicol | 运行时打包至前端 dist | https://github.com/frenic/csstype |
| `entities` | `7.0.1` | `BSD-2-Clause` | Copyright (c) Felix Böhm | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/fb55/entities |
| `estree-walker` | `2.0.2` | `MIT` | Copyright (c) 2015-20 [these people](https://github.com/Rich-Harris/estree-walker/graphs/contributors) | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/Rich-Harris/estree-walker |
| `magic-string` | `0.30.21` | `MIT` | Copyright 2018 Rich Harris | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/Rich-Harris/magic-string |
| `nanoid` | `3.3.20` | `MIT` | Copyright 2017 Andrey Sitnik <andrey@sitnik.ru> | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/ai/nanoid |
| `picocolors` | `1.1.1` | `ISC` | Copyright (c) 2021-2024 Oleksii Raspopov, Kostiantyn Denysov, Anton Verinov | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/alexeyraspopov/picocolors |
| `postcss` | `8.5.34` | `MIT` | Copyright 2013 Andrey Sitnik <andrey@sitnik.es> | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/postcss/postcss |
| `source-map-js` | `1.3.0` | `BSD-3-Clause` | Copyright (c) 2009-2011, Mozilla Foundation and contributors | Vue 传递依赖（SFC 编译/SSR 工具链） | https://github.com/7rulnik/source-map-js |
| `three` | `0.187.0` | `MIT` | Copyright © 2010-2026 three.js authors | 运行时打包至前端 dist | https://github.com/mrdoob/three.js |
| `typescript` | `6.0.3` | `Apache-2.0` | Copyright (c) Microsoft Corporation | 编译期 / `@vue/compiler-sfc` 可选 peer（不打入运行时 dist） | https://github.com/microsoft/TypeScript |
| `vue` | `3.5.47` | `MIT` | Copyright (c) 2018-present, Yuxi (Evan) You | 运行时打包至前端 dist | https://github.com/vuejs/core |

> 注：`@tauri-apps/api` 采用 `Apache-2.0 OR MIT` 双许可（Copyright (c) 2017 - Present Tauri Apps Contributors），PackStudio 完整保留两种许可文本（[`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt)、[`LICENSES/MIT.txt`](./LICENSES/MIT.txt)）。

---

## 第四部分：Rust / Tauri 桌面端运行时依赖归属（`src-tauri/Cargo.lock`）

以下信息经 `src-tauri/Cargo.toml`、`src-tauri/Cargo.lock`、`cargo metadata` 及 `cargo tree --edges normal,no-proc-macro` 针对 **macOS (`aarch64-apple-darwin`)** 与 **Windows (`x86_64-pc-windows-msvc`)** 两个发布目标逐项核实。

- **桌面端直接运行时依赖（`src-tauri/Cargo.toml`）**：
  - `tauri 2.13.0`（`Apache-2.0 OR MIT`）
  - `tauri-plugin-dialog 2.9.0`（`Apache-2.0 OR MIT`）
  - `serde 1.0.230`（`MIT OR Apache-2.0`）
  - `serde_json 1.0.157`（`MIT OR Apache-2.0`）
  - `rusqlite 0.43.0`（`MIT`，启用 `bundled` 特性，经 `libsqlite3-sys 0.40.0` 静态内嵌 **SQLite `3.54.1`**）
- **统计总览**：跨 macOS（141 个）与 Windows（139 个）发布目标，实际静态链接进入桌面端二进制的非 proc-macro 运行时 Rust crate 共计 **165** 个：
  - **1 个 `MPL-2.0`**：`option-ext 0.2.0`（已在第 1.3 节详细披露并随包附完整 MPL-2.0 文本）
  - **15 个 `Unicode-3.0`**：ICU4X 系列 crates（见第 4.2 节）
  - **149 个宽松开源许可 crates**：`MIT`、`Apache-2.0`、`BSD-3-Clause`、`Zlib`、`Unlicense`、`0BSD`、`CC0-1.0`、`MIT-0` 及其组合/双许可
- **构建期 / 过程宏依赖说明**：`tauri-build`、`tauri-macros` 及其仅在编译期用于 HTML 预处理的过程宏传递依赖（如 `dom_query`、`cssparser`、`selectors`、`dtoa-short` 等）仅运行于编译宿主机，**不会**链接进最终分发的桌面端可执行文件。

### 4.1 SQLite 静态内嵌库（Public Domain）

PackStudio 通过 `rusqlite 0.43.0`（`features = ["bundled"]`）→ `libsqlite3-sys 0.40.0` 静态链接了 **SQLite `3.54.1`**（源码头文件实测：`SQLITE_VERSION "3.54.1"` / `SQLITE_VERSION_NUMBER 3054001`）。SQLite 源代码由作者贡献至 **公共领域（Public Domain）**（<https://www.sqlite.org/copyright.html>）。

### 4.2 ICU4X / Unicode-3.0 系列归属与版权声明

以下 15 个运行时 crate 均源自 Unicode ICU4X 项目（<https://github.com/unicode-org/icu4x>），采用 **`Unicode-3.0`** 许可证：
`icu_collections 2.4.0`、`icu_locale_core 2.4.0`、`icu_normalizer 2.4.0`、`icu_normalizer_data 2.4.0`、`icu_properties 2.4.0`、`icu_properties_data 2.4.0`、`icu_provider 2.4.0`、`litemap 0.8.3`、`potential_utf 0.1.6`、`tinystr 0.8.5`、`writeable 0.6.4`、`yoke 0.8.4`、`zerofrom 0.1.8`、`zerotrie 0.2.5`、`zerovec 0.11.9`。

- Copyright © 2020-2024 Unicode, Inc.
- Portions of ICU4X may have been adapted from ICU4C and/or ICU4J. ICU 1.8.1 to ICU 57.1 © 1995-2016 International Business Machines Corporation and others.
- 完整官方许可文本见 **[`LICENSES/Unicode-3.0.txt`](./LICENSES/Unicode-3.0.txt)**。

### 4.3 关键 Apache-2.0 / BSD-3-Clause / Zlib / COPYRIGHT 归属保留

- **`tao 0.38.0`**（`Apache-2.0`，Tauri Apps Contributors / Winit Contributors，<https://github.com/tauri-apps/tao>）：完整文本见 [`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt)。
- **`dpi 0.1.2`**（`Apache-2.0 AND MIT`，Winit Contributors，<https://github.com/rust-windowing/winit>）：完整文本见 [`LICENSES/Apache-2.0.txt`](./LICENSES/Apache-2.0.txt) 与 [`LICENSES/MIT.txt`](./LICENSES/MIT.txt)。
- **`brotli 9.1.5`**（`BSD-3-Clause AND MIT`）、**`brotli-decompressor 6.4.2`**（`BSD-3-Clause/MIT`）、**`alloc-no-stdlib 3.0.0`** & **`alloc-stdlib 0.3.0`**（`BSD-3-Clause`）：Dropbox, Inc. & Contributors，完整文本见 [`LICENSES/BSD-3-Clause.txt`](./LICENSES/BSD-3-Clause.txt) 与 [`LICENSES/MIT.txt`](./LICENSES/MIT.txt)。
- **`foldhash 0.2.0`**（`Zlib`，Copyright (c) 2024 Orson Peters，<https://github.com/orlp/foldhash>）：完整文本见 [`LICENSES/Zlib.txt`](./LICENSES/Zlib.txt)。
- **`utf8_iter 1.1.0`** & **`utf_types 1.0.0`**（`Apache-2.0 OR MIT`，上游 `COPYRIGHT` 声明：Copyright Mozilla Foundation）。
- **`core-graphics 0.25.0`** & **`unicode-segmentation 1.14.0`**（`MIT OR Apache-2.0`，上游 `COPYRIGHT` 声明：Licensed under the Apache License, Version 2.0 or the MIT license, at your option）。
- 注：经扫描全部 165 个运行时 crate 源码目录，均未携带额外的 Apache-2.0 `NOTICE` 文件；上述所有 `COPYRIGHT` 与许可文本均已完整保留。

### 4.4 Rust 运行时静态链接 Crate 完整清单（共 165 项，按名称排序）

| Crate | Locked Version | License | Target Platform(s) | Upstream Repository |
| --- | --- | --- | --- | --- |
| `adler2` | `2.0.1` | `0BSD OR MIT OR Apache-2.0` | macOS | https://github.com/oyvindln/adler2 |
| `aho-corasick` | `1.1.5` | `Unlicense OR MIT` | macOS/Windows | https://github.com/BurntSushi/aho-corasick |
| `alloc-no-stdlib` | `3.0.0` | `BSD-3-Clause` | macOS/Windows | https://github.com/dropbox/rust-alloc-no-stdlib |
| `alloc-stdlib` | `0.3.0` | `BSD-3-Clause` | macOS/Windows | https://github.com/dropbox/rust-alloc-no-stdlib |
| `anyhow` | `1.0.105` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/anyhow |
| `base64` | `0.23.1` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/marshallpierce/rust-base64 |
| `bitflags` | `2.13.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/bitflags/bitflags |
| `block2` | `0.6.2` | `MIT` | macOS | https://github.com/madsmtm/objc2 |
| `brotli` | `9.1.5` | `BSD-3-Clause AND MIT` | macOS/Windows | https://github.com/dropbox/rust-brotli |
| `brotli-decompressor` | `6.4.2` | `BSD-3-Clause/MIT` | macOS/Windows | https://github.com/dropbox/rust-brotli-decompressor |
| `bytes` | `1.12.2` | `MIT` | macOS/Windows | https://github.com/tokio-rs/bytes |
| `cfb` | `0.14.0` | `MIT` | macOS/Windows | https://github.com/mdsteele/rust-cfb |
| `cfg-if` | `1.0.5` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/cfg-if |
| `cookie` | `0.18.3` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/SergioBenitez/cookie-rs |
| `core-foundation` | `0.10.1` | `MIT OR Apache-2.0` | macOS | https://github.com/servo/core-foundation-rs |
| `core-foundation-sys` | `0.8.7` | `MIT OR Apache-2.0` | macOS | https://github.com/servo/core-foundation-rs |
| `core-graphics` | `0.25.0` | `MIT OR Apache-2.0` | macOS | https://github.com/servo/core-foundation-rs |
| `core-graphics-types` | `0.2.0` | `MIT OR Apache-2.0` | macOS | https://github.com/servo/core-foundation-rs |
| `crc32fast` | `1.5.6` | `MIT OR Apache-2.0` | macOS | https://github.com/srijs/rust-crc32fast |
| `crossbeam-channel` | `0.5.17` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/crossbeam-rs/crossbeam |
| `crossbeam-utils` | `0.8.23` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/crossbeam-rs/crossbeam |
| `ctor` | `1.0.14` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/mmastrac/linktime |
| `deranged` | `0.5.9` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/jhpratt/deranged |
| `dirs` | `7.0.0` | `MIT OR Apache-2.0` | macOS/Windows | https://codeberg.org/dirs/dirs-rs |
| `dirs-sys` | `0.5.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dirs-dev/dirs-sys-rs |
| `dispatch2` | `0.3.1` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `dpi` | `0.1.2` | `Apache-2.0 AND MIT` | macOS/Windows | https://github.com/rust-windowing/winit |
| `dunce` | `1.0.5` | `CC0-1.0 OR MIT-0 OR Apache-2.0` | macOS/Windows | https://gitlab.com/kornelski/dunce |
| `embed_plist` | `1.2.2` | `MIT OR Apache-2.0` | macOS | https://github.com/nvzqz/embed-plist-rs |
| `equivalent` | `1.0.3` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/indexmap-rs/equivalent |
| `erased-serde` | `0.4.11` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/erased-serde |
| `fallible-iterator` | `0.3.0` | `MIT/Apache-2.0` | macOS/Windows | https://github.com/sfackler/rust-fallible-iterator |
| `fallible-streaming-iterator` | `0.1.9` | `MIT/Apache-2.0` | macOS/Windows | https://github.com/sfackler/fallible-streaming-iterator |
| `fdeflate` | `0.3.7` | `MIT OR Apache-2.0` | macOS | https://github.com/image-rs/fdeflate |
| `flate2` | `1.1.11` | `MIT OR Apache-2.0` | macOS | https://github.com/rust-lang/flate2-rs |
| `fnv` | `1.0.7` | `Apache-2.0 / MIT` | macOS/Windows | https://github.com/servo/rust-fnv |
| `foldhash` | `0.2.0` | `Zlib` | macOS/Windows | https://github.com/orlp/foldhash |
| `foreign-types` | `0.5.0` | `MIT/Apache-2.0` | macOS | https://github.com/sfackler/foreign-types |
| `foreign-types-shared` | `0.3.1` | `MIT/Apache-2.0` | macOS | https://github.com/sfackler/foreign-types |
| `form_urlencoded` | `1.2.3` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/servo/rust-url |
| `getrandom` | `0.3.4` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-random/getrandom |
| `glob` | `0.3.4` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/glob |
| `hashbrown` | `0.17.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/hashbrown |
| `hashlink` | `0.12.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/djc/hashlink |
| `http` | `1.6.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/hyperium/http |
| `icu_collections` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_locale_core` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_normalizer` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_normalizer_data` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_properties` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_properties_data` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `icu_provider` | `2.4.0` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `idna` | `1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/servo/rust-url/ |
| `idna_adapter` | `1.2.2` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/hsivonen/idna_adapter |
| `indexmap` | `2.14.2` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/indexmap-rs/indexmap |
| `infer` | `0.22.0` | `MIT` | macOS/Windows | https://github.com/bojand/infer |
| `itoa` | `1.0.19` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/itoa |
| `json-patch` | `5.0.0` | `MIT/Apache-2.0` | macOS/Windows | https://github.com/idubrov/json-patch |
| `jsonptr` | `0.8.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/chanced/jsonptr |
| `keyboard-types` | `0.8.3` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-windowing/keyboard-types |
| `libc` | `0.2.191` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/libc |
| `libsqlite3-sys` | `0.40.0` | `MIT` | macOS/Windows | https://github.com/rusqlite/rusqlite |
| `litemap` | `0.8.3` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `lock_api` | `0.4.14` | `MIT OR Apache-2.0` | Windows | https://github.com/Amanieu/parking_lot |
| `log` | `0.4.35` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/log |
| `memchr` | `2.8.4` | `Unlicense OR MIT` | macOS/Windows | https://github.com/BurntSushi/memchr |
| `mime` | `0.3.18` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/hyperium/mime |
| `miniz_oxide` | `0.8.9` | `MIT OR Zlib OR Apache-2.0` | macOS | https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide |
| `miniz_oxide` | `0.9.1` | `MIT OR Zlib OR Apache-2.0` | macOS | https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide |
| `muda` | `0.22.2` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/muda |
| `num-conv` | `0.2.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/jhpratt/num-conv |
| `objc2` | `0.6.5` | `MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-app-kit` | `0.3.2` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-core-foundation` | `0.3.2` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-encode` | `4.1.0` | `MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-exception-helper` | `0.1.1` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-foundation` | `0.3.2` | `MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-quartz-core` | `0.3.2` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-uniform-type-identifiers` | `0.3.2` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `objc2-web-kit` | `0.3.2` | `Zlib OR Apache-2.0 OR MIT` | macOS | https://github.com/madsmtm/objc2 |
| `option-ext` | `0.2.0` | `MPL-2.0` | macOS/Windows | https://github.com/soc/option-ext |
| `parking_lot` | `0.12.5` | `MIT OR Apache-2.0` | Windows | https://github.com/Amanieu/parking_lot |
| `parking_lot_core` | `0.9.12` | `MIT OR Apache-2.0` | Windows | https://github.com/Amanieu/parking_lot |
| `percent-encoding` | `2.3.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/servo/rust-url/ |
| `phf` | `0.14.0` | `MIT` | macOS/Windows | https://github.com/rust-phf/rust-phf |
| `phf_shared` | `0.14.0` | `MIT` | macOS/Windows | https://github.com/rust-phf/rust-phf |
| `pin-project-lite` | `0.2.19` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/taiki-e/pin-project-lite |
| `plist` | `1.10.5` | `MIT` | macOS/Windows | https://github.com/ebarnard/rust-plist/ |
| `png` | `0.18.1` | `MIT OR Apache-2.0` | macOS | https://github.com/image-rs/image-png |
| `potential_utf` | `0.1.6` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `powerfmt` | `0.2.1` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/jhpratt/powerfmt |
| `quick-xml` | `0.42.0` | `MIT` | macOS/Windows | https://github.com/tafia/quick-xml |
| `raw-window-handle` | `0.6.2` | `MIT OR Apache-2.0 OR Zlib` | macOS/Windows | https://github.com/rust-windowing/raw-window-handle |
| `regex` | `1.13.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/regex |
| `regex-automata` | `0.4.19` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/regex |
| `regex-syntax` | `0.8.12` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/rust-lang/regex |
| `rfd` | `0.18.0` | `MIT` | macOS/Windows | https://github.com/PolyMeilex/rfd |
| `rusqlite` | `0.43.0` | `MIT` | macOS/Windows | https://github.com/rusqlite/rusqlite |
| `same-file` | `1.0.6` | `Unlicense/MIT` | macOS/Windows | https://github.com/BurntSushi/same-file |
| `scopeguard` | `1.2.0` | `MIT OR Apache-2.0` | Windows | https://github.com/bluss/scopeguard |
| `semver` | `1.0.28` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/semver |
| `serde` | `1.0.230` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/serde-rs/serde |
| `serde-untagged` | `0.1.9` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/serde-untagged |
| `serde_core` | `1.0.230` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/serde-rs/serde |
| `serde_json` | `1.0.157` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/serde-rs/json |
| `serde_spanned` | `1.1.3` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/toml-rs/toml |
| `serde_with` | `3.25.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/jonasbb/serde_with/ |
| `serialize-to-javascript` | `0.1.2` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/chippers/serialize-to-javascript |
| `simd-adler32` | `0.3.10` | `MIT` | macOS | https://github.com/mcountryman/simd-adler32 |
| `siphasher` | `1.0.4` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/jedisct1/rust-siphash |
| `smallvec` | `1.16.6` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/smallvec/smallvec |
| `softbuffer` | `0.4.8` | `MIT OR Apache-2.0` | Windows | https://github.com/rust-windowing/softbuffer |
| `stable_deref_trait` | `1.2.1` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/storyyeller/stable_deref_trait |
| `tao` | `0.38.0` | `Apache-2.0` | macOS/Windows | https://github.com/tauri-apps/tao |
| `tauri` | `2.13.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/tauri |
| `tauri-plugin-dialog` | `2.9.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/plugins-workspace |
| `tauri-plugin-fs` | `2.8.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/plugins-workspace |
| `tauri-runtime` | `2.13.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/tauri |
| `tauri-runtime-wry` | `2.13.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/tauri |
| `tauri-utils` | `2.11.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/tauri |
| `thiserror` | `2.0.21` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/thiserror |
| `time` | `0.3.55` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/time-rs/time |
| `time-core` | `0.1.9` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/time-rs/time |
| `tinystr` | `0.8.5` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `tokio` | `1.54.1` | `MIT` | macOS/Windows | https://github.com/tokio-rs/tokio |
| `toml` | `1.2.3+spec-1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/toml-rs/toml |
| `toml_datetime` | `1.1.3+spec-1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/toml-rs/toml |
| `toml_parser` | `1.1.7+spec-1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/toml-rs/toml |
| `toml_writer` | `1.2.0+spec-1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/toml-rs/toml |
| `tracing` | `0.1.44` | `MIT` | Windows | https://github.com/tokio-rs/tracing |
| `tracing-core` | `0.1.36` | `MIT` | Windows | https://github.com/tokio-rs/tracing |
| `typeid` | `1.0.3` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/dtolnay/typeid |
| `unicode-segmentation` | `1.14.0` | `MIT OR Apache-2.0` | Windows | https://github.com/unicode-rs/unicode-segmentation |
| `url` | `2.5.9` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/servo/rust-url |
| `urlpattern` | `0.6.0` | `MIT` | macOS/Windows | https://github.com/denoland/rust-urlpattern |
| `utf8_iter` | `1.1.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/hsivonen/utf8_iter |
| `utf_types` | `1.0.0` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/hsivonen/utf_types |
| `uuid` | `1.29.3` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/uuid-rs/uuid |
| `walkdir` | `2.5.1` | `Unlicense/MIT` | macOS/Windows | https://github.com/BurntSushi/walkdir |
| `web-time` | `1.1.0` | `MIT OR Apache-2.0` | macOS/Windows | https://github.com/daxpedda/web-time |
| `webview2-com` | `0.39.1` | `MIT` | Windows | https://github.com/wravery/webview2-rs |
| `webview2-com-sys` | `0.39.1` | `MIT` | Windows | https://github.com/wravery/webview2-rs |
| `winapi-util` | `0.1.11` | `Unlicense OR MIT` | Windows | https://github.com/BurntSushi/winapi-util |
| `window-vibrancy` | `0.8.1` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/tauri-plugin-vibrancy |
| `windows` | `0.62.2` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-collections` | `0.3.2` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-core` | `0.62.2` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-future` | `0.3.2` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-link` | `0.101.0` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-link` | `0.2.1` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-numerics` | `0.3.1` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-result` | `0.4.1` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-strings` | `0.5.1` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-sys` | `0.101.0` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-sys` | `0.61.2` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-threading` | `0.2.1` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `windows-version` | `0.1.7` | `MIT OR Apache-2.0` | Windows | https://github.com/microsoft/windows-rs |
| `winnow` | `1.0.5` | `MIT` | macOS/Windows | https://github.com/winnow-rs/winnow |
| `writeable` | `0.6.4` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `wry` | `0.58.2` | `Apache-2.0 OR MIT` | macOS/Windows | https://github.com/tauri-apps/wry |
| `yoke` | `0.8.4` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `zerofrom` | `0.1.8` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `zerotrie` | `0.2.5` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `zerovec` | `0.11.9` | `Unicode-3.0` | macOS/Windows | https://github.com/unicode-org/icu4x |
| `zmij` | `1.0.23` | `MIT` | macOS/Windows | https://github.com/dtolnay/zmij |

---

## 第五部分：许可文本完整性核验方式

本仓库及打包产物通过以下方式确保第三方许可声明持续与锁文件同步：

1. 运行 `python3 scripts/prepare_sidecar_bundle.py`（或 `npm run bundle:sidecar`）组装侧车运行时，自动将 `LICENSE`、`THIRD_PARTY_LICENSES.md`、`LICENSES/` 全部 12 份官方许可文本以及上游 `cv2/LICENSE-3RD-PARTY.txt`、`numpy-2.5.5.dist-info/licenses/LICENSE.txt`、CPython `LICENSE.txt` 完整随包输出至 `src-tauri/resources/sidecar-runtime/` 并记录于 `bundle_manifest.json`。
2. 单元测试 `sidecar/tests/test_license_notices.py` 自动校验：三处清单 `license` 字段一致性、`THIRD_PARTY_LICENSES.md` 对各锁文件关键版本与合规条款的覆盖、`LICENSES/` 完整文本完整性以及 `scripts/prepare_sidecar_bundle.py` 的许可打包输出与缺件拦截行为。
