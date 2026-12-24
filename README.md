# StructuraLab

**A local-first Windows workbench for traceable structural biology figures and measurements.** Open PDB or mmCIF files in Mol*, measure the distance between two atoms, and revisit the source file, atom selection, and saved 3D view behind an exported figure.

**Status:** `1.1.0-dev.2` source preview for a single user on a local Windows machine. No public installer is included, and the project license has not been finalized.

[Try the bundled 1CRN example](#try-the-bundled-1crn-example) · [中文快速上手](#第一次测距) · [Give feedback](https://github.com/luohao000526-glitch/StructuraLab/issues)

## Try the bundled 1CRN example

1. Use Windows 11 x64, 64-bit CPython 3.12 with venv and pip, Node.js 24 with npm, and Edge or Chrome with WebGL. Clone or extract the source into a new, writable folder. Make sure ports 3000 and 8000 are free.
2. Run `Setup-StructuraLab.cmd` to install the dependencies and build the app. This step needs internet access. Run `Start-StructuraLab.cmd` to open the workbench.
3. Open **1CRN 分步引导** (1CRN walkthrough) and follow the prompts to bring in the bundled [1CRN mmCIF](tests/fixtures/1CRN.cif). No separate structure download is needed. For a concrete distance check, use **model 1**, select author chain **A** and residue **THR 1**, then choose **N** (backbone nitrogen) for atom A and **CA** (α carbon) for atom B. The expected distance from the deposited coordinates is **1.4980 Å**.
4. Reopen the measurement in **分析任务** (analysis tasks) to review its inputs and result. Save a 3D view and reopen it from the figure record to restore the camera before exporting a PNG.
5. Run `Stop-StructuraLab.cmd` when you are done. Closing the browser tab does not stop the local services.

When reporting a problem, please include the version, Windows version, steps to reproduce, and expected and actual results in [GitHub Issues](https://github.com/luohao000526-glitch/StructuraLab/issues). Use the public 1CRN example when possible; do not attach private structures or research data.

## 中文简介

StructuraLab 把结构文件、三维视图、计算记录和图片保存在同一个本地项目里。你可以从一份 PDB 或 mmCIF 开始，选中两个原子做测距，再从绘图记录回到当时的模型、镜头和原始文件。

当前版本为 **1.1.0-dev.2**，供单人本机使用。仓库提供开发预览版源码，不含安装包、个人项目或第三方工具的可执行文件。项目源码许可尚未确认。

## 在 Windows 上启动

建议使用 Windows 11 x64、64 位 CPython 3.12（含 venv 和 pip）、Node.js 24（含 npm），以及支持 WebGL 的 Edge 或 Chrome。开发验证环境使用 Python 3.12.10。请将代码放入新的、可写的目录，保留旧版程序和数据。

1. 下载并解压源码，或用 Git 克隆此仓库。
2. 在根目录双击 **`Setup-StructuraLab.cmd`**。首次安装需要联网获取 Python 和前端依赖，并在本机完成构建。请先确认端口 3000 和 8000 空闲。
3. 双击 **`Start-StructuraLab.cmd`**，浏览器会打开 [本机工作台](http://localhost:3000)。若浏览器未打开，可先查看 [服务状态](http://127.0.0.1:8000/api/health)。
4. 使用完毕后运行 **`Stop-StructuraLab.cmd`**。只关闭浏览器标签页时，本地服务仍会继续运行。

若电脑中有多个 Python 版本，可在运行安装脚本前将环境变量 `STRUCTURALAB_PYTHON` 指向目标 Python 3.12 解释器的绝对路径。

## 第一次测距

- **跟着示例做**。打开左侧的「1CRN 分步引导」，按提示导入示例，在模型 1 中选择作者链 A、残基 THR 1，将原子 A 选为 N（主链氮）、原子 B 选为 CA（α 碳），提交测距。根据沉积坐标计算的预期结果为 **1.4980 Å**。示例无需远程下载。
- **使用自己的结构**。进入「项目文件」，点「上传文件」，选择 PDB、mmCIF 或 FASTA。可先用 [1CRN.cif](tests/fixtures/1CRN.cif) 试跑，正确解析后应有 327 个原子。结构文件可打开三维视图，FASTA 可在「序列分析」中查看。
- **回看和分享**。在「分析任务」查看输入、参数、执行日志和结果。保存三维视图后，可从绘图记录恢复视角，下载 PNG 或带有状态和校验清单的 ZIP。分享前请检查文件名、元数据和图中内容。

## 能做什么

| 工作 | 产物 |
| --- | --- |
| 项目文件管理和按 PDB ID 导入 | 原始文件、SHA-256、版本和使用记录 |
| Mol* 三维浏览和两原子测距 | 对应源坐标和编号的原子选择与距离报告 |
| 模型、链、组分和替代构象筛选 | 新的 mmCIF 和修改清单，保留源文件 |
| 结构与序列分析 | 结构摘要、序列摘要、残基映射和任务历史 |
| 可选的 US-align 和 MAFFT | 双结构比对、序列比对和位置映射 |

US-align 和 MAFFT 需按各自条款另行取得。程序在 `tools/usalign` 和 `tools/mafft` 查找匹配的程序和 `installation.json`，也可用 `STRUCTURALAB_TOOLS_DIR` 指定两者的父目录。运行前会执行完整性检查。安装布局和校验规则见 [US-align 适配器](engines/alignment/usalign.py) 和 [MAFFT 适配器](engines/msa/mafft.py)。缺少工具时，对应功能不可用。

## 数据与运行边界

- 工作台为本机单用户设计，请勿把端口转发到公网。按 PDB ID 导入时会向 RCSB 请求对应条目。本地文件无需上传到外部计算服务。
- 默认数据目录为仓库下的 `data/`，可用 `STRUCTURALAB_DATA_DIR` 指定其他目录。SQLite 当前使用第 6 版数据结构。旧版迁移请在副本上操作，回退时使用原版程序及原版数据。
- 可用根目录的 Backup、Restore 和 Migrate 脚本备份、还原和迁移已登记的记录。请妥善保管未加密的备份。请勿向 GitHub 提交私有结构、研究库、备份、日志或含个人信息的截图。
- 结构和几何结果用于查看与核对输入数据，不能单独支持生物学结论。

## 开发与验证

前端位于 [apps/web](apps/web)，使用 Next.js、React 和 Mol*。本地 FastAPI 服务位于 [apps/api](apps/api)，计算和解析逻辑位于 [engines](engines)。运行安装脚本后，在仓库根目录用 PowerShell 执行以下检查。

~~~powershell
$p = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $p -I -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-win-x64.lock -r requirements-dev-win-x64.lock
& $p -I -m pip --isolated check
& $p -m pytest -q tests -k "not test_native_ and not bundled_shell"
Push-Location apps\web
$env:NEXT_TELEMETRY_DISABLED = "1"
npm.cmd run typecheck
node --test tests\*.mjs
npm.cmd run build
Pop-Location
~~~

上面的 Python 命令仅运行基础测试。配置两种可选程序后，用 `& $p -m pytest -q tests` 运行包含原生工具集成测试的完整套件。

<details>
<summary>构建和复验独立 Windows 桌面包</summary>

先按运行锁文件准备 Windows x64 CPython 3.12 的完整 wheel 目录。在上一步的 PowerShell 会话中执行以下命令。输出目录须位于源码树之外且尚不存在。

~~~powershell
$wheels = (Resolve-Path ..\runtime-wheels).Path
& $p -I -B -X utf8 scripts\build_workbench_release.py --output ..\new-release --wheelhouse $wheels
~~~

独立桌面包默认使用 `127.0.0.1:8772`，与上述源码模式的两个端口不同。桌面包仍需用户安装 Python 3.12。打包不包含 Node.js、CPython、MAFFT 或 US-align。重新分发前请核查依赖和相应许可、实际打包清单、签名及目标系统兼容性。

实包回归需要 Node、Playwright 和 Edge。以下命令中的 `python` 应指向完整的 64 位 CPython 3.12 安装。迁移测试还需要已核验的旧版本包及旧依赖，并使用空闲的 8766 端口。

~~~powershell
python -I -B -X utf8 scripts\verify_desktop.py --zip ..\new-release\StructuraLab-1.1.0-dev.2-windows-x64-offline.zip --output ..\qa-fresh
python -I -B -X utf8 scripts\verify_legacy_migration.py --zip ..\new-release\StructuraLab-1.1.0-dev.2-windows-x64-offline.zip --output ..\qa-migrate --r6 ..\verified-r6-package --r7 ..\verified-r7-package --legacy-wheels ..\verified-legacy-wheels
~~~

[scripts/verify_workbench_layout.py](scripts/verify_workbench_layout.py) 可使用独立 Edge 和合成数据进行桌面与窄屏检查。基线用冻结的 1.0 ZIP 和 `--baseline`，候选版使用新 ZIP。两次需指定不同的新目录。

</details>

## 反馈与许可

反馈问题时请提供版本、操作系统、可复现步骤和预期结果。优先使用公开的 1CRN 示例复现问题。

项目源码的开源许可尚待权利人确认。第三方依赖和样例数据适用各自条款，详见 [第三方材料与数据来源](THIRD_PARTY_NOTICES.md)。
