# Chengxuan · 澄选

**Local end-of-day watchlist, screener, and post-close review workspace for Shanghai equities and index funds**

[![Release](https://img.shields.io/github/v/release/rowanjove/Chengxuan?color=194bc1&label=release)](https://github.com/rowanjove/Chengxuan/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%20x64-194bc1)
![Python](https://img.shields.io/badge/python-3.11%20x64-3776ab)
[![Code License](https://img.shields.io/badge/code%20license-Apache%202.0-2ea44f)](#license-and-third-party-notices)

[简体中文](README.md) · **English**　|　[**Download for Windows x64 (v0.1.0)**](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip) · [Release notes and checksum](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0) · [Quick Start](#quick-start) · [Run from Source](#run-from-source)

---

Chengxuan brings **Shanghai Main Board stocks**, **Shanghai-listed ETFs**, and **off-exchange index funds** into a single local workspace. After the market closes, review the daily shortlist of qualifying candidates, open any instrument to inspect why it qualified, check the next-session observation range and initial protection line, and see which risks or disclosures still require verification.

The app runs locally on Windows (binding only to `127.0.0.1`) and opens in your desktop browser. No sign-up or brokerage account is required, and the software cannot place orders.

![Daily shortlist and a 520-session trading range with review and exit conditions](docs/screenshots/daily.png)

*Screenshots show the running Chinese-language interface using fictional instruments and simulated prices.*

## Key Features

- **Daily Focus & Candidate Memo** — Summarizes up to two Main Board stocks, two Shanghai ETFs, and one off-exchange fund after the close (leaving slots empty when bars, corporate-action adjustments, or trading status are incomplete), alongside tabs for **520-session ranges**, **range rebounds**, **trend pullbacks**, and **off-exchange funds**. Selecting a candidate displays its qualification basis, next-session opening range, upper target zone, protection line, exit conditions, and calculation notes.
- **Unified Screener & Side-by-Side Comparison** — Search and filter across Main Board stocks, ETFs, and off-exchange index funds. Filter exchange-traded instruments by technical pattern, 1-month / 3-month return, and daily turnover, or filter funds by share class (A / C), subscription status, and cross-border exposure. Exclude ST and delisting-risk names by default, and compare **2 to 4 instruments side by side**.
- **Watchlist & Adjustment-Aware Charts** — Switch between line charts and daily candlesticks across 1-month to 1-year windows. Where verified adjustment factors are available locally, toggle between **unadjusted** and **forward-adjusted** prices with synchronized closing summaries and event notices. Refresh reference quotes manually or on an interval during market hours.
- **Post-Close Archives & Outcome Tracking** — View archived closing briefs and corporate announcements locally, or replay frozen snapshots offline. Expand **清单复盘与策略检验** (Shortlist Review & Strategy Checks) to inspect candidate outcomes after **1, 5, and 20 trading sessions** (excluding transaction costs and not representing fills) alongside historical validation summaries.

| Screener | Watchlist |
| --- | --- |
| [![Filter by pattern, performance and turnover](docs/screenshots/screener.png)](docs/screenshots/screener.png) | [![Daily candles, volume and closing summary](docs/screenshots/watch.png)](docs/screenshots/watch.png) |
| Filter by pattern, return, or turnover and compare 2 to 4 instruments; check fund share classes and subscription status. | Switch between a line chart and daily candles; where adjustment data is available, the closing summary follows the selected price basis. |

> [!IMPORTANT]
> **For personal research only.** The app cannot place orders and does not provide investment advice. None of the built-in screens have passed out-of-sample performance checks. Online quotes may lag, and corporate disclosures, adjustment factors, or fund NAVs may be incomplete. Opening ranges are for next-session review only; verify published NAVs and subscription limits with the fund provider and distributor.

## Quick Start

### 1. Download, Verify, and Launch

Download [Chengxuan-0.1.0-windows-x64.zip](https://github.com/rowanjove/Chengxuan/releases/download/v0.1.0/Chengxuan-0.1.0-windows-x64.zip). The executable is unsigned; verify the archive against the SHA-256 published on the [release page](https://github.com/rowanjove/Chengxuan/releases/tag/v0.1.0) in PowerShell:

```powershell
Get-FileHash .\Chengxuan-0.1.0-windows-x64.zip -Algorithm SHA256
```

Extract the full archive to a **short, writable path** and double-click **澄选.exe**. Keep the launcher window running (it can stay minimized) and leave the `runtime` folder next to it.

### 2. Fetch End-of-Day Data & Add Symbols

Click **立即更新** (Update Now) or **更新盘后数据** (Update Post-Close Data) to download listings, prices, fund NAVs, and announcements. Open **选股选基** (Screener) or **我的自选** (Watchlist), search by name or code, and click **＋ 自选** to add an instrument. To preview a sample report offline without fetching live data, run the `demo` command below.

### 3. Import Long-History Daily Bars (Optional)

Before importing historical bars, **run an initial update so listings are populated**. Then click **导入通达信日线** (Import TongdaXin Daily Bars) in the launcher window and choose a TongdaXin daily ZIP archive you have permission to use (entries such as `sh/lday/sh600000.day` are supported):

- **Range rebound / Trend pullback screens**: require at least **251 valid daily bars**
- **520-session long-range screen**: requires at least **520 valid daily bars**
- **Data basis limitation**: raw daily bars alone cannot establish corporate-action adjustment factors or historical trading status

### 4. Schedule Automatic Daily Updates (Optional)

Click **开启每日自动更新** (Enable Daily Auto-Update) to register a **19:30** scheduled task under the current Windows user. Use **Beijing time (UTC+8)** and keep the computer powered on, signed in, and connected. **Disable the scheduled task in the app before moving or renaming the folder.**

## Data, Backups, and Privacy

| Local Path | Contents |
| --- | --- |
| `private/sh-watch.json` | Watchlist symbols (optional local config files also live under `private/`) |
| `local/` | Local SQLite databases (`live.sqlite`, `demo.sqlite`) and cached snapshots |
| `output/` | Generated HTML closing briefs, risk-evidence pages, and offline demo archives |
| `backups/` | SQLite database backups |

- **Backups & upgrades** — Close the launcher and wait for any running update to finish before backing up `private/`, `local/`, `output/`, and `backups/`. When upgrading, keep your old folder intact and migrate data into a freshly extracted directory.
- **Network requests & plaintext storage** — The app connects on first launch. Quote refreshes, online searches, and post-close updates send relevant ticker symbols or search terms to third-party data providers; **keep personal details out of search fields**. Optional account CSV imports (see `templates/`) and settings are stored locally in **plaintext**.
- **Distribution scope** — The release excludes market databases, personal data, BaoStock, and internal research archives. Without historical trading status, the Main Board stock shortlist may remain empty. Historical experiments requiring original preregistration files (including `validate`) cannot be reproduced from the public distribution alone.

## Run from Source

Requires Windows x64, 64-bit CPython 3.11, and a modern desktop browser. Run the following commands in PowerShell from the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m swing check
.\.venv\Scripts\python.exe -m swing home --open
```

Common CLI and build commands:

| Task | PowerShell Command |
| --- | --- |
| Generate an offline sample report | `.\.venv\Scripts\python.exe -m swing demo --open` |
| Verify dependencies and database integrity | `.\.venv\Scripts\python.exe -m swing check` |
| Import a TongdaXin daily ZIP archive | `.\.venv\Scripts\python.exe -m swing history <path\to\lday.zip>` |
| Back up / restore the local database | `.\.venv\Scripts\python.exe -m swing backup` / `restore <backup.sqlite>` |
| Replay a frozen historical snapshot | `.\.venv\Scripts\python.exe -m swing replay --snapshot <id> --open` |
| Run the regression test suite | `.\.venv\Scripts\python.exe -m unittest discover -s tests` |
| Build the Windows launcher (`澄选.exe`) | `.\launcher\build.ps1` |

In the portable distribution, replace `.\.venv\Scripts\python.exe` with `.\runtime\python.exe`. Scheduled tasks require the compiled `澄选.exe` launcher. The optional history provider is pinned in [requirements-history.lock](requirements-history.lock), and sample settings are documented in [config.example.json](config.example.json).

## License and Third-Party Notices

The original code and launcher artwork are licensed under [Apache License 2.0](LICENSE). Third-party components retain their own licenses. In particular, the simulation engine [PyBroker](https://github.com/edtechre/pybroker/blob/master/LICENSE) is licensed under Apache 2.0 with the **Commons Clause**, which restricts selling it as defined in that license (meaning the bundled distribution as a whole is not Apache-only).

Review [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) before redistribution or commercial use. The software license does not grant redistribution rights to market quotes, fund NAVs, or corporate announcements.
