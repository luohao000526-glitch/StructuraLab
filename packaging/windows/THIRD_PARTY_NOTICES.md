# 第三方材料记录 · StructuraLab Desktop

本文件记录 Windows 桌面包中的第三方材料及其来源。项目源码的授权见源码仓库根目录的许可说明。各项第三方材料适用各自条款。

- **浏览器构建。** notices/frontend-inventory.json 收录生产依赖锁定版本、声明许可及从精确安装包保留的现有通知。它是浏览器构建的依赖上界，并非每一项都包含在交付 JS 中。Next、React、React DOM、Mol*、lucide-react 的许可文本随包存放。Next.js 和 SWC 的原生可执行模块、Node.js、npm 不在桌面包内。@next/env、@next/swc-win32-x64-msvc、client-only 的锁定包声明 MIT，但未找到单独的许可文件；以原件与构建映射为准，不为这些包推断版权文字。
- **Python 运行依赖。** notices/python-wheels.json 逐个列出锁定版、SHA-256、ZIP 中的路径与保留的许可证。离线包含未经重新编译或修改的标准发布文件；不分发 CPython 本体，也不含开发测试依赖或外部求解器。
- **演示数据。** PDB 1CRN 的坐标文件，以及基于同一坐标生成的封面画面，是来自 wwPDB 档案的公开演示材料。PDB 条目的作者、引文与元数据保留，勿把研究论文正文或标识误认为一并许可。资料入口：https://www.rcsb.org/structure/1CRN 。坐标数据许可政策：https://www.wwpdb.org/about/usage-policies （CC0 1.0）；许可证：https://creativecommons.org/publicdomain/zero/1.0/ 。本次工作流测试另用合成文件，不用任何个人研究数据。
- **可选扩展。** MAFFT、US-align 未分发。缺少它们时，本地浏览、合成数据验证过的基础分析及保存图片正常；需单独安装的版本、条款及兼容性不由本包承诺。

重新分发桌面包前，请核对实际构建包含的文件、相应条款和通知，并在独立系统上验证安装和签名。
