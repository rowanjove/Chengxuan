# 澄选 · Chengxuan

**面向沪市主板股票、沪市 ETF 与场外指数基金的本地盘后观察与自选复盘工具**

[![Release](https://img.shields.io/github/v/release/rowanjove/Chengxuan?color=194bc1&label=release)](https://github.com/rowanjove/Chengxuan/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%20x64-194bc1)
![Python](https://img.shields.io/badge/python-3.11%20x64-3776ab)
[![Code License](https://img.shields.io/badge/code%20license-Apache%202.0-2ea44f)](#许可与第三方声明)

**简体中文** · [English](README_EN.md)　|　[**下载 Windows x64 免安装版 (v0.1.0)**](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip) · [版本说明与校验文件](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0) · [快速开始](#快速开始) · [从源码运行](#从源码运行)

---

澄选将**沪市主板股票**、**沪市 ETF** 和**场外指数基金**放在同一张本地自选与观察表里。每个交易日收盘后，先看当天符合观察条件的候选清单，再点开具体标的，逐项核对入选原因、次日开盘观察区间、初始保护线以及尚待核实的风险。

程序在 Windows 本机运行（本地服务仅监听 `127.0.0.1`），通过桌面浏览器打开，无需注册账号，不绑定证券账户，也不提供任何交易下单功能。

![每日关注：左侧为收盘候选清单，右侧为 520 个交易日长期箱体、观察区间与退出条件](docs/screenshots/daily.png)

*截图来自实际运行的中文界面，图中标的与行情均为虚构演示数据。*

## 功能概览

- **每日关注与候选备忘** — 收盘后生成「每日精选」（最多列出 2 只沪市主板股票、2 只沪市 ETF 和 1 只场外基金；缺少日线、复权依据或股票交易状态时对应位置留空），并支持按**长期箱体（520 日）**、**震荡回升**、**趋势回调**与**场外基金**分类查看。点选任一标的即可查看入选依据、次日开盘观察区间、卖区、保护线、退出条件及计算依据。
- **选股选基与并排对比** — 统一检索沪市主板、沪市 ETF 和场外指数基金。场内支持按技术形态、近 1 月 / 3 月涨跌幅与日成交额过滤；场外基金支持查看 A / C 份额类别、申购状态（开放 / 限大额 / 暂停）与跨境属性。默认可排除 ST 及退市风险名称，支持勾选 **2 至 4 只标的并排比较**。
- **我的自选与复权图表** — 在同一视图跟踪跨品种自选，切换折线走势图与日 K 线（近 1 月至近 1 年）。本机具备可核验复权依据时可切换**不复权 / 前复权**，收盘小结与筛选依据随所选价格口径同步更新；盘中支持按固定间隔或手动刷新参考报价。
- **盘后归档与清单复盘** — 内置「收盘简报」与「公司公告」本地视图，支持按冻结快照离线回放历史报告；展开首页「清单复盘与策略检验」，可查看候选标的在第 **1、5、20 个交易日**后的跟踪记录（不计交易成本，不代表实际成交）及历史检验结果。

| 选股选基 | 我的自选 |
| --- | --- |
| [![按形态、涨跌幅和成交额筛选，并排对比候选标的](docs/screenshots/screener.png)](docs/screenshots/screener.png) | [![自选列表、日 K 线、成交量和收盘小结](docs/screenshots/watch.png)](docs/screenshots/watch.png) |
| 按形态、涨跌幅和成交额筛选，选 2 至 4 项并排比较；场外基金可查看份额类别和申购状态。 | 在走势图和日 K 线之间切换；复权依据齐全时可切换前复权，收盘小结与相关公告同屏核对。 |

> [!IMPORTANT]
> **研究用途与风险边界**：本程序仅供个人研究，不能下单，也不构成投资建议。内置筛选规则尚未通过样本外收益验证；报价可能延迟，公告、复权依据与基金净值可能缺失。场内开盘区间仅作次日核对参考，场外净值和申购限额请以基金披露及销售渠道为准。

## 快速开始

### 1. 下载校验与启动

下载 [Chengxuan-0.1.0-windows-x64.zip](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip)。可执行文件未做代码签名，解压前可在 PowerShell 中核对压缩包 SHA-256 是否与[发布页](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0)一致：

```powershell
Get-FileHash .\Chengxuan-0.1.0-windows-x64.zip -Algorithm SHA256
```

将压缩包**完整解压到可写的短路径**，双击 **澄选.exe** 启动。使用期间请保留启动器小窗（可最小化）及同目录的 `runtime` 文件夹。

### 2. 更新盘后数据与添加自选

首次打开后，点击「立即更新」或右上角「更新盘后数据」，联网拉取名册、行情、基金净值与公司公告。随后前往「选股选基」或「我的自选」搜索名称或代码，点击「＋ 自选」。如果只想先离线查看报告示例，可运行下方的 `demo` 命令。

### 3. 导入长期日线（可选）

启用长期技术形态筛选前，请**先完成一次名册更新**，再点击启动器窗口的「导入通达信日线」，选择你有权使用的通达信日线 ZIP（支持 `sh/lday/sh600000.day` 等目录结构）：

- **震荡回升 / 趋势回调**：至少需要 **251 根**有效日线
- **长期箱体**：至少需要 **520 根**有效日线
- **数据口径限制**：原价日线本身不能代替复权因子或历史交易状态

### 4. 开启每日自动更新（可选）

点击首页右上方的「开启每日自动更新」，程序会在当前 Windows 登录用户下注册每日 **19:30** 的计划任务。请使用**北京时间**，并在该时段保持电脑开机、已登录和联网。**移动或重命名程序目录前，请先在界面中关闭每日自动更新。**

## 数据、备份与隐私

| 本地路径 | 保存内容 |
| --- | --- |
| `private/sh-watch.json` | 个人自选列表（自定义配置文件等同样保存在 `private/` 下） |
| `local/` | SQLite 本地数据库（`live.sqlite`、`demo.sqlite`）与缓存文件 |
| `output/` | 生成的收盘简报、风险证据与离线演示 HTML 归档 |
| `backups/` | 数据库备份文件 |

- **备份与版本迁移** — 退出启动器并等待后台更新完全结束后，备份 `private/`、`local/`、`output/` 和 `backups/`。升级新版本时请先保留旧目录，只向全新解压的目录迁移上述数据。
- **网络请求与本地明文存储** — 首次启动会尝试联网。报价刷新、在线搜索与数据更新会向第三方数据源发送所需的证券代码或查询词，**请勿在搜索框输入私人信息**。账户 CSV 导入（模板见 `templates/`）是可选项，账本和配置文件均以**明文**保存在本机。
- **公开包范围** — 发布包不含市场历史数据库、个人资料、BaoStock 或内部研究档案。缺少历史交易状态时，主板每日精选可能为空；需要原始预登记文件的历史实验（包括 `validate`）无法仅凭公开包复现。

## 从源码运行

需要 Windows x64、64 位 CPython 3.11 和现代桌面浏览器。在项目根目录打开 PowerShell 执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m swing check
.\.venv\Scripts\python.exe -m swing home --open
```

常用维护与开发命令：

| 操作 | PowerShell 命令 |
| --- | --- |
| 用虚构数据生成离线演示日报 | `.\.venv\Scripts\python.exe -m swing demo --open` |
| 检查依赖与本地数据库完整性 | `.\.venv\Scripts\python.exe -m swing check` |
| 导入通达信日线压缩包 | `.\.venv\Scripts\python.exe -m swing history <path\to\lday.zip>` |
| 备份 / 恢复本地数据库 | `.\.venv\Scripts\python.exe -m swing backup` / `restore <backup.sqlite>` |
| 按冻结快照 ID 回放历史报告 | `.\.venv\Scripts\python.exe -m swing replay --snapshot <id> --open` |
| 执行回归测试 | `.\.venv\Scripts\python.exe -m unittest discover -s tests` |
| 编译 Windows 启动器（`澄选.exe`） | `.\launcher\build.ps1` |

在免安装版目录中执行 Python 命令时，将 `.\.venv\Scripts\python.exe` 替换为 `.\runtime\python.exe`。定时计划任务依赖编译后的 `澄选.exe` 启动器。可选历史数据源的锁定版本见 [requirements-history.lock](requirements-history.lock)，配置项示例见 [config.example.json](config.example.json)。

## 许可与第三方声明

澄选原创代码和启动器图标采用 [Apache License 2.0](LICENSE)。第三方组件保留各自许可。其中模拟撮合使用的 [PyBroker](https://github.com/edtechre/pybroker/blob/master/LICENSE) 附有 **Commons Clause**，限制其条款定义的销售行为（因此包含依赖的整体分发包并非纯 Apache-2.0）。

重新分发或提供商业/收费服务前，请仔细阅读 [NOTICE](NOTICE) 和 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。软件许可不授予任何行情、基金净值或公司公告数据的再分发权。
