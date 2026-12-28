# Chengxuan · 澄选

[简体中文](README.md) · **English**　|　[Download for Windows x64](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip) · [Release notes and checksum](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0)

Chengxuan is a local watchlist and end-of-day screener for Shanghai Main Board stocks, Shanghai-listed ETFs and off-exchange index funds. Open a shortlist after the close, select a security and see why it qualified, which price range to review and what still needs checking. The app runs on Windows and opens in your browser. No sign-up or brokerage account is required.

![Daily shortlist and a 520-session trading range with review conditions](docs/screenshots/daily.png)

*Screenshots show the running Chinese-language app with fictional instruments and simulated prices.*

## Get started

1. Download the ZIP and extract it to a short, writable path. Double-click **澄选.exe**. Keep the launcher open and leave the `runtime` folder alongside it. The executable is unsigned. Compare the output of `Get-FileHash .\Chengxuan-0.1.0-windows-x64.zip` in PowerShell with the published SHA-256.
2. Select **立即更新** or **更新盘后数据** to fetch listings, prices, fund NAVs and announcements. Open **选股选基**, search by name or code, and click **＋ 自选** to add a symbol. For an offline sample report, use the demo command below.
3. For longer histories, update the listings first. Choose **导入通达信日线** in the launcher and select a TongdaXin daily ZIP you have permission to use. Entries such as `sh/lday/sh600000.day` are supported. Rebound and trend screens need at least 251 valid bars, and the long-range screen needs 520. Raw bars alone cannot establish corporate action adjustments or trading status.
4. Optionally select **开启每日自动更新** to register a 19:30 task for the current Windows user. Use Beijing time and keep the computer on, signed in and connected. Disable the task before moving the folder.

## After the close

| Screener | Watchlist |
| --- | --- |
| [![Filter by pattern, performance and turnover](docs/screenshots/screener.png)](docs/screenshots/screener.png) | [![Daily candles, volume and closing summary](docs/screenshots/watch.png)](docs/screenshots/watch.png) |
| Filter by pattern, return or turnover. Compare two to four instruments, or check fund share classes and subscription status. | Switch between a line chart and daily candles. Where adjustment data is available, the closing summary follows the selected price basis. |

The daily list holds up to two stocks, two ETFs and one off-exchange fund. Missing bars, adjustments or trading status can leave slots empty. Expand **清单复盘与策略检验** to review observations after 1, 5 and 20 trading sessions. These observations exclude transaction costs and do not represent fills.

**For research only.** The app cannot place orders. The screens have not passed out-of-sample performance checks. Quotes may lag and disclosures may be incomplete. Opening ranges are for next-session review. Check published NAVs and subscription limits with the fund provider and distributor.

## Data and privacy

- The watchlist lives in `private/sh-watch.json`, the database in `local/` and reports in `output/`. Close the launcher and let updates finish before backing up these folders and `backups/`. Keep the old copy and migrate data into a fresh extraction.
- The app tries to connect on first launch. Quote requests, online searches and data updates send relevant symbols or search terms to third-party providers. Keep personal details out of search fields. Optional account records and settings are stored locally without encryption.
- The download excludes market databases, personal data, BaoStock and internal research archives. Without historical trading status, the stock shortlist may be empty. Experiments that require original preregistration files, including `validate`, cannot be reproduced from this distribution alone.

## Run from source

Use Windows x64, 64-bit CPython 3.11 and a modern browser. Run these commands in PowerShell from the repository root.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m swing check
.\.venv\Scripts\python.exe -m swing home --open
```

| Task | PowerShell command |
| --- | --- |
| Generate a sample report offline | `.\.venv\Scripts\python.exe -m swing demo --open` |
| Run the tests | `.\.venv\Scripts\python.exe -m unittest discover -s tests` |
| Build the Windows launcher | `.\launcher\build.ps1` |

In the portable build, replace `.\.venv\Scripts\python.exe` with `.\runtime\python.exe`. Scheduled updates require the compiled launcher. The optional history provider is pinned in [requirements-history.lock](requirements-history.lock).

## License

The original code and launcher artwork are licensed under [Apache License 2.0](LICENSE). Third-party licenses apply separately. The simulation engine [PyBroker](https://github.com/edtechre/pybroker/blob/master/LICENSE) includes the Commons Clause, which restricts selling it as defined in that license. Review the [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.txt) before redistribution or commercial use. Data providers retain their rights to market data and announcements.
