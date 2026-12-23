<div align="center">

# 🛠️ TIPTOP GP5.0 MCP Toolkit

**讓支援 MCP 的 AI 助理直接連線 AP 主機，安全地查詢、修改、編譯、連結與檢核 TIPTOP ERP GP5.0（Genero 2.02）程式與資料庫**

![Version](https://img.shields.io/badge/version-1.3.2-2563eb?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab?style=flat-square&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-16a34a?style=flat-square)
![TIPTOP](https://img.shields.io/badge/TIPTOP-GP5.0%20%7C%20Genero%202.02-f59e0b?style=flat-square)
![Protocol](https://img.shields.io/badge/Protocol-MCP%20(stdio)%20%2B%20CLI-7c3aed?style=flat-square)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0ea5e9?style=flat-square)

[✨ 核心特色](#-核心特色) · [🏗️ 架構與流程](#-架構與流程) · [🚀 快速開始](#-快速開始) · [🧰 工具總覽](#-工具總覽) · [🛡️ 安全機制](#-安全機制) · [⚙️ 設定說明](#-設定說明) · [❓ 常見問題](#-常見問題)

</div>

---

> [!NOTE]
> 本 Repository 中的 AP 主機位址與登入資訊皆為**範例佔位值**：`10.10.10.10`（`tiptop-ap`）、帳號/密碼 `tiptop` / `tiptop`、`hostkey` 為空白。使用前請先修改 `tiptop.config.json` 並執行 `python tiptop.py setup` 設定實際密碼。完整中文匯入步驟另見 [`INSTALL.md`](./INSTALL.md)。

---

## ✨ 核心特色

| 分類 | 亮點 | 說明 |
| :--- | :--- | :--- |
| ⚡ **高速連線** | 單一共享 SSH 工作階段 | 以 PuTTY `plink` 維持單一連線，免去每次呼叫重複登入，單次操作約 `0.2s` |
| 🔐 **憑證安全** | Windows DPAPI 加密 + Host Key 固定 | 密碼依個人 Windows 帳號加密保存，透過暫存 `-pwfile` 登入後立即刪除；可釘選 `hostkey` 防中間人攻擊 |
| 🪞 **安全編輯** | 本地鏡像 + 併發衝突偵測 | 檔案先 `pull` 至本地 `work/`（含 Git 版本紀錄），編輯後先 `diff` 再 `push`；若伺服器檔案已變更，會自動拒絕覆蓋 |
| 🔤 **格式保留** | 換行與舊編碼相容 | 保留原檔 CRLF / LF；讀取、比對與檢查支援 UTF-8 → CP950 → GB18030 自動解碼，並避免覆寫損毀舊編碼檔案 |
| ⚙️ **自動編譯連結** | 一鍵 `build` + 結構化錯誤 | 依 `gal_file` 自動找出受影響的程式執行 `r.c2` / `r.l2`；編譯錯誤解析為含行號、欄號、錯誤碼與原始碼的結構化 `errors[]` |
| 🗄️ **唯讀資料庫** | 雙引擎 SQL + 系統字典查詢 | 支援 `DBMS_XMLGEN` 與 `sqlplus` 自動切換，內建 `program`、`table`、`dict` 查詢與嚴格唯讀驗證 |
| 🧩 **標準化客製** | `copy_to_cust` + `lint` | 客製化複製時自動調整 `top.global`、`cl_setup` 與既有客製 `WITH FORM`，並列出仍連結標準物件的程式清單 |
| 🔄 **雙介面支援** | MCP Server + CLI 共用 | 同一套 26 個工具同時支援 stdio MCP 協定與命令列 `python tiptop.py <tool> key=value`，僅依賴 Python 標準函式庫 |

---

## 🏗️ 架構與流程

### 系統架構

```mermaid
flowchart LR
    U["👩‍💻 開發者 / AI 助理"]
    U --> MCP["🔌 MCP Server\n(tiptop.py mcp)"]
    U --> CLI["💻 CLI\n(tiptop.py tool)"]

    MCP --> CORE["⚙️ tiptop_dev 核心層\n(26 個共用工具 / 安全守門 / Lint)"]
    CLI --> CORE

    CORE --> LOCAL["📁 本地工作區\nwork/ (Git 鏡像)\nbackups/ (推播前備份)\nlogs/audit.jsonl (稽核)"]
    CORE --> CRED["🔐 DPAPI 憑證\n(Windows 使用者專屬)"]
    CORE --> SSH["🔒 共享 PuTTY plink\n(Host Key 驗證)"]

    SSH --> AP["🖥️ TIPTOP AP 主機\n($TOP / $CUST / Genero 2.02)"]
    AP --> COMP["🛠️ r.c2 / r.l2 / r.f2 / r.s2"]
    AP --> DB["🗄️ Oracle DB (唯讀查詢)\ntq.4gl (XML) / sqlplus"]
```

### 標準開發與異動流程

```mermaid
flowchart LR
    A["1️⃣ 定位\nprogram / find\ngrep / list_modules"] --> B{"客製檔存在?"}
    B -- 否 --> C["copy_to_cust\n建立客製副本"]
    C --> D["2️⃣ 下載鏡像\npull"]
    B -- 是 --> D
    D --> E["3️⃣ 本地編輯\n保留編碼與換行\n加上異動註解"]
    E --> F["4️⃣ 規範檢查\nlint / diff"]
    F --> G["5️⃣ 一鍵建置\nbuild\n(備份 → push → r.c2 → r.l2)"]
    G --> H{"編譯/連結成功?"}
    H -- 否 --> I["檢視 errors[]\n修正本地鏡像"]
    I --> F
    H -- 是 --> J["✅ 回報結果\n(必要時 backups / restore)"]
```

---

## 🚀 快速開始

### 📋 前置需求

| 項目 | 需求 | 驗證指令 |
| :--- | :--- | :--- |
| 作業系統 | Windows 10 / 11 | — |
| Python | 3.10 以上，安裝時勾選 **Add python.exe to PATH**（無須額外 `pip install`） | `python --version` |
| PuTTY | `plink.exe`（預設 `C:\Program Files\PuTTY\plink.exe`，或在 `PATH` 上） | `plink -V` |
| Git | Git for Windows | `git --version` |
| 網路與帳號 | 可連至 AP 主機 SSH 22 埠，並備妥個人授權的連線密碼 | — |

### 🪜 安裝步驟（每位 Windows 使用者執行一次）

1. **取得專案**
   ```powershell
   git clone https://github.com/wcworkcamp-prog/tiptop-gp-mcp.git D:\TIPTOP
   cd D:\TIPTOP
   ```

2. **設定 AP 主機資訊**（編輯 `tiptop.config.json`）
   - 將 `host` 由佔位值 `10.10.10.10` 改為實際 AP 主機 IP。
   - 確認 `user`（預設範例為 `tiptop`）。
   - 建議先以 PuTTY 核對主機指紋後，將 `SHA256:...` 填入 `hostkey`：
     ```powershell
     & "C:\Program Files\PuTTY\plink.exe" -ssh tiptop@<AP_HOST> exit
     ```

3. **設定個人 SSH 密碼**（以 DPAPI 加密，僅本人 Windows 帳號可解密）
   ```powershell
   python tiptop.py setup
   ```

4. **驗證連線**
   ```powershell
   python tiptop.py info
   ```
   看到 `HOST`、`TOP`、`CUST`、`ORACLE_SID` 與 `FGLCOMP` 資訊即代表連線成功。

5. **註冊至本機支援 MCP 的 AI 工具**
   ```powershell
   python tiptop.py install all --dry-run   # 預覽將變更的設定檔（不寫入）
   python tiptop.py install all             # 自動偵測並寫入設定與技能檔（原檔自動備份）
   ```
   - 其他支援 stdio MCP 的客戶端，可輸出通用 JSON 設定後自行貼上：
     ```powershell
     python tiptop.py install --print
     ```
   - 需要攜帶至其他電腦安裝（**不含密碼與 `work/`**）時，可打包可攜式 zip：
     ```powershell
     python tiptop.py export
     # 亦可指定目標主機產生專屬安裝包：
     python tiptop.py export --host=192.0.2.10 --hostname=erp-ap
     ```

6. **重啟 AI 用戶端**，即可載入 `tiptop` MCP Server。

---

## 🧰 工具總覽

共提供 **26 個工具**，MCP 與 CLI 完全互通。

### 🔎 連線與探索

| 工具 | 說明 | 關鍵參數 |
| :--- | :--- | :--- |
| `info` | 檢查 SSH 連線，回傳 `TOP`、`CUST`、`ORACLE_SID`、`FGLCOMP` 與可寫狀態 | `env` |
| `list_modules` | 列出 `$CUST`（`topcust`）與 `$TOP`（`tiptop`）模組目錄 | `env`, `scope`, `allow_prod` |
| `find` | 依檔名關鍵字搜尋程式與畫面檔（深度 5 層；預設排除 `/42m/`） | `query`, `kinds`, `limit`, `allow_prod` |
| `grep` | 搜尋伺服器原始碼（預設固定字串 `grep -F`，可開 `regex` / `ignore_case`） | `pattern`, `module`, `scope`, `ext`, `context` |
| `read` | 含行號讀取遠端檔案片段（不建立本地鏡像；要修改請改用 `pull`） | `path`, `start`, `end`, `allow_prod` |

### 🔁 同步、比對與規範檢查

| 工具 | 說明 | 關鍵參數 |
| :--- | :--- | :--- |
| `pull` | 下載遠端檔案至 `work/<env>/...` 並記錄 md5 基線 | `path`, `force`, `allow_prod` |
| `status` | 列出鏡像檔案狀態（本地是否有修改；`check_remote=true` 可檢查遠端是否異動） | `env`, `check_remote` |
| `diff` | 產生伺服器現況與本地鏡像之間的 unified diff | `path`, `allow_prod` |
| `push` | 上傳本地鏡像（衝突偵測、自動雙備份、保留換行與去 BOM、原子寫入、稽核紀錄） | `path`, `force`, `reason`, `remote_backup`, `allow_std` |
| `patch` | 精準字串取代（經由本地鏡像與完整推播安全檢查；拒絕非 UTF-8 檔防亂碼） | `path`, `old`, `new`, `replace_all`, `allow_std` |
| `lint` | 依編碼規範檢查 `.4gl` / `.per` / `.4fd`（縮排、Tab、註解、`top.global`/`WITH FORM`、檔頭註解於 `DATABASE`/`GLOBALS` 前等） | `path`, `server`, `allow_prod` |

### ⚙️ 編譯、連結、客製與重建

| 工具 | 說明 | 關鍵參數 |
| :--- | :--- | :--- |
| `build` | 一站式：`push`（若有變更）→ `r.c2` → 依 `gal_file` 自動 `r.l2` 連結受影響程式 | `path`, `link` (`auto`/`none`/清單), `allow_std` |
| `compile` | 對伺服器現況執行單一 `.4gl` 編譯（`r.c2`），回傳結構化 `errors[]` | `path` / `module`+`prog`, `allow_std` |
| `link` | 以 `r.l2` 連結指定程式或 `lib` / `sub` / `qry` 為 `.42r` | `programs`, `env` |
| `compile_form` | 編譯畫面檔為 `.42f`（`mode=auto` 優先使用 `r.f2.4fd`，否則 `r.f2.per`） | `path` / `module`+`form`, `mode`, `allow_std` |
| `copy_to_cust` | 複製標準檔至 `$CUST` 客製區，修正引用並列出仍連結標準物件的程式清單 | `std_path`, `cust_module`, `overwrite`, `reason` |
| `compile_schema` | ⚠️ 執行 `r.s2` 重建 `<db>.sch`（會先備份舊 schema，失敗自動還原） | `db`, `table`, `env` |
| `rebuild_status` | 唯讀檢視最新 `rebuild.*.out` 與 `rebuild.err` 尾端內容 | `env`, `tail`, `allow_prod` |
| `rebuild` | ⚠️ 檢視紀錄或批次編譯/連結模組；`full_rebuild` 需 `confirm_destructive=true` | `mode`, `modules`, `shared_libs`, `confirm_destructive` |

### 🗄️ 資料庫與字典查詢

| 工具 | 說明 | 關鍵參數 |
| :--- | :--- | :--- |
| `program` | 查詢程式名稱（`gaz_file`）、執行指令（`zz_file`）與連結物件清單（`gal_file`） | `prog_id`, `lang`, `allow_prod` |
| `table` | 查詢資料表欄位、型態、PK、`ds.sch` 欄位數與中文說明（`gaq_file`） | `name`, `lang`, `allow_prod` |
| `sql` | 執行單一唯讀 `SELECT` / `WITH`（`engine=auto`：XML 轉寬表或超長查詢自動切換 `sqlplus`） | `query`, `max_rows`, `engine`, `allow_prod` |
| `dict` | 查詢系統設定：`reverse_link`、`message`、`qry`、`module`、`form` | `kind`, `target`, `lang`, `max_rows`, `allow_prod` |

### 🛡️ 備份、還原與診斷

| 工具 | 說明 | 關鍵參數 |
| :--- | :--- | :--- |
| `backups` | 列出指定檔案在本地保留的推播前備份清單（最新優先） | `path`, `env` |
| `restore` | ⚠️ 將指定備份還原回伺服器（會先備份伺服器目前版本） | `backup_file`, `allow_std` |
| `shell` | ⚠️ 載入環境 profile 後執行診斷用 ksh 指令（預設阻擋寫入/破壞指令） | `command`, `allow_write`, `timeout`, `allow_prod` |

### 💻 CLI 呼叫範例

```powershell
python tiptop.py tools                                                   # 列出所有工具
python tiptop.py program prog_id=aapt110                                 # 查詢程式結構
python tiptop.py table name=apa_file                                     # 查詢資料表欄位與說明
python tiptop.py build path=cap/4gl/saapt110.4gl                         # 推播 + 編譯 + 自動連結
python tiptop.py sql "query=select gaz03 from gaz_file where gaz01='aapt110'"
```

---

## 🛡️ 安全機制

### 環境權限分級

| 環境 | 預設路徑 | `writable` | `require_allow_prod` | 預設行為 |
| :--- | :--- | :---: | :---: | :--- |
| `toptest` | `/u1/toptest` | ✅ `true` | `false` | 預設開發環境，唯一允許寫入 |
| `topstd` | `/u1/topstd` | 🔒 `false` | `false` | 唯讀參考環境 |
| `topprod` | `/u1/topprod` | 🔒 `false` | ⚠️ `true` | 唯讀且受保護；所有讀取與相關 `shell` 指令皆須明確帶入 `allow_prod=true` |

### 多層防護設計

- **🔐 機密零落地**：絕不將密碼寫入設定檔、命令列或 Git；DPAPI 加密檔不可複製給其他 Windows 使用者。
- **🚫 標準碼保護**：`$TOP` 標準程式在所有寫入/編譯工具中預設受保護，須明確確認 `allow_std=true` 才可異動。
- **💾 雙重備份與稽核**：`push` / `patch` / `build` 會建立本地 `backups/<env>/` 備份、記錄至 `logs/audit.jsonl`；當 `remote_backup_default=true` 時，額外在伺服器保留當日首版的 `<name>_YYMMDD` 備份。
- **⚔️ 併發保護**：`pull` 時記錄 md5 基線，推播前若偵測到伺服器檔案已被他人修改，將拒絕覆蓋。
- **🧱 唯讀 SQL 守門**：只允許單一 `SELECT` / `WITH`，禁用 `HOST` 與變數替換（`&` 視為字面值）；`TIPTOP_RO_USER/_PASS/_SRC`（或 `..._<ENV>`）環境變數僅用於 `sqlplus` 引擎。
- **✍️ 團隊可追溯性與異動規範**：若多人共用 `tiptop` SSH 帳號，請於修改處加上異動標籤（例如 `#FUN-xxxxxxx` / `#MOD-...` + 日期 + 作者）：
  - 檔頭註解一律加在註解區塊**最後一列**（`DATABASE` / `GLOBALS` 之前）。
  - 新增的 `FUNCTION` 一律加在 **`.4gl` 程式碼最後面**。
  - 註解作者預設小寫 **`by AI`**（例：`#FUN-2612001 261223 by AI`）；若有指定人員則依指定。

> [!TIP]
> 在支援工具權限控管的 AI 用戶端中，建議將以下高風險工具保留為**每次手動確認**：`shell`、`restore`、`rebuild`、`copy_to_cust`、`compile_schema`。

---

## ⚙️ 設定說明

`tiptop.config.json`（不含任何密碼）：

| 欄位 | 預設值（範例） | 說明 |
| :--- | :--- | :--- |
| `host` | `"10.10.10.10"` | AP 主機 IP 或主機名稱（範例佔位值，請改為實際位址） |
| `user` | `"tiptop"` | SSH 登入帳號（範例佔位值） |
| `hostkey` | `""` | 釘選的 SSH 主機金鑰指紋（`SHA256:...`），留空則沿用 PuTTY 快取 |
| `plink` | `"C:\\Program Files\\PuTTY\\plink.exe"` | `plink.exe` 路徑 |
| `default_env` | `"toptest"` | 未指定 `env` 時的預設環境 |
| `envs` | `toptest` / `topstd` / `topprod` | 各環境的 `profile`、`root`、`writable`、`require_allow_prod` 設定 |
| `genero_dev` | `"/u1/genero.dev"` | Genero 開發工具路徑 |
| `remote_helper_dir` | `"/u1/usr/tiptop/..."` | 遠端唯讀 SQL 輔助程式 `tq.4gl` 自動部署目錄 |
| `remote_backup_default` | `true` | 推播時是否預設建立伺服器每日 `<name>_YYMMDD` 備份 |
| `work_dir` / `backup_dir` / `log_dir` | `"work"` / `"backups"` / `"logs"` | 本地鏡像、備份與稽核紀錄目錄 |
| `command_timeout` | `180` | 遠端指令逾時秒數 |
| `max_output_chars` | `60000` | 單次輸出字元上限 |

---

## 📁 專案結構與測試

```text
tiptop-gp-mcp/
├── tiptop.py                    # CLI 與 MCP server 統一入口
├── tiptop.config.json           # AP 主機、環境權限與路徑設定（不含密碼）
├── INSTALL.md                   # 中文安裝與跨工具匯入指南
├── 使用說明.html                 # 圖文版使用說明頁
├── reference/
│   └── tiptop_functions.md      # 標準 cl_* 函式速查參考
├── tiptop_dev/
│   ├── server.py                # stdio MCP Server
│   ├── tools.py                 # 26 個工具 Schema 與分派註冊表
│   ├── ops.py                   # 核心遠端作業實作
│   ├── conn.py                  # 共享 PuTTY plink 連線管理
│   ├── cred.py                  # Windows DPAPI 憑證存取
│   ├── config.py                # 設定載入與環境檢查
│   ├── lint.py                  # 編碼規範檢查與客製化改寫規則
│   ├── errparse.py              # Genero 編譯錯誤結構化解析
│   ├── agents.py                # 多工具自動註冊與可攜式 zip 匯出
│   └── remote/tq.4gl            # 遠端唯讀 SQL 輔助程式
├── tests/                       # 離線單元測試（假 AP 目錄結構）
├── work/                        # 本地鏡像工作區（執行時產生，Git 管理）
├── backups/                     # 本地推播前備份（執行時產生）
└── logs/audit.jsonl             # 操作稽核紀錄（執行時產生）
```

### 執行離線測試

```powershell
python -m unittest discover tests
```

---

## ❓ 常見問題

| 狀況 | 可能原因 | 處理方式 |
| :--- | :--- | :--- |
| `'python' 不是內部或外部命令` | Python 未加入系統 `PATH` | 重新執行安裝檔並勾選 **Add python.exe to PATH** |
| `plink not found` | PuTTY 未安裝或路徑不同 | 安裝 PuTTY，或在 `tiptop.config.json` 更新 `plink` 路徑 |
| 主機金鑰驗證失敗 | `hostkey` 空白未快取，或與實際不符 | 以 `plink -ssh <user>@<host> exit` 核對指紋後更新 `hostkey` |
| `push` 拒絕覆蓋 | 遠端檔案在 `pull` 後被其他人修改 | 先執行 `diff` 檢查差異，再視情況重新 `pull` 套用修改 |
| `topprod` 讀取被拒 | 受到 `require_allow_prod` 保護 | 確認確實需要查詢正式區後，再明確加上 `allow_prod=true` |
| `patch` 拒絕非 UTF-8 檔 | 原檔為 CP950 / GB18030 等舊編碼 | 避免直接文字取代導致亂碼；先確認原檔編碼與異動方式 |

---

## 📦 更新與版本紀錄

### 更新方式

```powershell
cd D:\TIPTOP
git pull
```
密碼、`work/`、`backups/` 與 `logs/` 皆會保留，無須重新 `setup`；更新後重啟 AI 用戶端即可載入新版。

### 近期版本

- **`v1.3.2`**：明確訂定程式異動規範（檔頭註解加於 `DATABASE`/`GLOBALS` 前最後一列、新增 `FUNCTION` 置於 `.4gl` 檔尾、作者預設小寫 `by AI` 除非指定人員）；`lint` 的 `header_comment` 檢查範圍放寬為整個檔頭區塊（不再限前 60 行），並同步更新 `SKILL.md`、MCP `INSTRUCTIONS`、`tools.py`、`使用說明.html` 與離線測試。
- **`v1.3.1`**：修正 `export --host --hostname` 替換既有主機標籤時的重複問題並補齊回歸測試；釐清佔位登入資訊說明。
- **`v1.3.0`**：強化全工具 `topprod` 讀取守門（`allow_prod`）、修正 SQL 驗證與 `sqlplus` 安全性（停用 `HOST`、字面值 `&`、密碼改走 stdin）、新增遠端每日備份與編碼警告、`link_modules` 自動略過非程式物件。
