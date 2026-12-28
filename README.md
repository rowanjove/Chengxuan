# 澄选 · Chengxuan

**简体中文** · [English](README_EN.md)　|　[下载 Windows x64 免安装版](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip) · [版本说明与校验文件](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0)

澄选把沪市主板股票、沪市 ETF 和场外指数基金放在同一张自选表里。收盘后，先看今天哪些标的符合观察条件，再点开一项，查看入选原因、价格区间和需要核实的风险。程序在 Windows 本机运行，用浏览器打开，无需注册或绑定证券账户。

![每日关注，左侧为收盘清单，右侧为 520 个交易日的长期箱体及观察条件](docs/screenshots/daily.png)

*截图来自实际运行的中文界面，使用虚构标的和模拟行情。*

## 第一次使用

1. 下载上方 ZIP，完整解压到可写的短路径，双击 **澄选.exe**。保留启动器窗口和同目录的 `runtime`。程序未签名，下载后可用 PowerShell 的 `Get-FileHash .\Chengxuan-0.1.0-windows-x64.zip` 与发布页的 SHA-256 对照。
2. 点击「立即更新」或「更新盘后数据」，联网获取名册、行情、净值和公告。到「选股选基」搜索名称或代码，点击「＋ 自选」。只想看界面和报告示例，也可以运行下方的离线演示。
3. 需要长期走势时，先完成名册更新，再在启动器点「导入通达信日线」，选择有权使用的日线 ZIP。支持 `sh/lday/sh600000.day` 这类目录结构。震荡和趋势筛选需要至少 251 根有效日线，长期箱体需要 520 根。原价日线不能代替复权因子或交易状态。
4. 如需自动更新，点击「开启每日自动更新」。程序会在当前 Windows 用户下注册 19:30 的计划任务。请使用北京时间，并保持开机、登录和联网。移动目录前先关闭计划任务。

## 盘后怎么用

| 选股选基 | 我的自选 |
| --- | --- |
| [![按形态、涨跌幅和成交额筛选](docs/screenshots/screener.png)](docs/screenshots/screener.png) | [![自选列表、日 K 线、成交量和收盘小结](docs/screenshots/watch.png)](docs/screenshots/watch.png) |
| 按形态、涨跌幅和成交额筛选，选 2 至 4 项并排比较。场外基金可查看份额和申购状态。 | 在走势图和日 K 线之间切换。复权依据齐全时可切换前复权，收盘小结同步更新。 |

「每日精选」最多列出两只股票、两只 ETF 和一只场外基金。缺少日线、复权依据或股票交易状态时，相关位置可能留空。展开「清单复盘与策略检验」，可查看第 1、5、20 个交易日的观察结果。记录不计交易成本，也不代表实际成交。

**仅供研究。** 程序不能下单，筛选规则没有通过样本外收益验证。报价可能延迟，公告和净值可能缺失。场内开盘区间只供次日核对，场外净值和申购额度以披露及销售渠道为准。

## 数据和隐私

- 自选保存在 `private/sh-watch.json`，数据库在 `local/`，报告在 `output/`。退出启动器并等更新结束后，备份这三个目录和 `backups/`。换版本时先保留旧目录，只向全新解压的目录迁移数据。
- 首次打开会尝试联网。报价、搜索和更新会向第三方数据源发送所需的证券代码、查询词等信息。请勿在搜索框输入私人信息。账户导入是可选项，账本和配置文件按明文保存在本机。
- 下载包不含市场数据库、个人资料、BaoStock 或内部研究档案。缺少历史状态时，主板精选可能为空。需要原始预登记文件的历史实验（包括 `validate`）无法仅凭公开包复现。

## 从源码运行

使用 Windows x64、CPython 3.11 x64 和现代浏览器。在项目根目录打开 PowerShell，执行以下命令。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m swing check
.\.venv\Scripts\python.exe -m swing home --open
```

| 操作 | PowerShell 命令 |
| --- | --- |
| 用虚构数据生成离线日报 | `.\.venv\Scripts\python.exe -m swing demo --open` |
| 执行回归测试 | `.\.venv\Scripts\python.exe -m unittest discover -s tests` |
| 编译 Windows 启动器 | `.\launcher\build.ps1` |

免安装版执行 Python 命令时，把 `.\.venv\Scripts\python.exe` 换成 `.\runtime\python.exe`。计划任务需要编译好的启动器。可选历史源的版本见 [requirements-history.lock](requirements-history.lock)。

## 许可

澄选原创代码和启动器图标采用 [Apache License 2.0](LICENSE)。第三方组件保留各自许可。模拟撮合使用的 [PyBroker](https://github.com/edtechre/pybroker/blob/master/LICENSE) 附有 Commons Clause，限制其条款定义的销售行为。重新分发或提供收费服务前，请阅读 [NOTICE](NOTICE) 和 [第三方声明](THIRD_PARTY_NOTICES.txt)。软件许可不授予行情或公告的再分发权。
