# TIPTOP AP MCP Server 匯出套件 (`tiptop-ap`)

本套件從 Antigravity 的 `tiptop-ap` MCP 環境完整匯出，採 **零第三方套件相依 (Zero-dependency Python stdlib)** 設計，可直接匯入 **OpenAI Codex (Desktop / CLI)**、**Claude Code**、**Claude Desktop**、**Cursor**、**Windsurf** 等支援 stdio MCP 的 AI 工具使用。

## 1. 目錄結構

- `scripts/tiptop_mcp.py` — Stdio MCP Server（暴露 17 個 `tiptop_*` 工具，含新版唯讀 `tiptop_query_sql`）
- `scripts/tiptop_client.py` — PuTTY (`plink`/`pscp`) 遠端執行與 CLI 工具（含 `sql` 子指令）
- `skill/SKILL.md` — `tiptop-4gl-dev` 完整操作與安全規範 Skill
- `skill/references/tiptop_functions.md` — TIPTOP 標準共用函式與 4GL 內建函式參考
- `skill/AGENTS_SNIPPET.md` — 可貼入專案 `CLAUDE.md` / `AGENTS.md` 的精簡規則
- `configs/` — 各平台設定範本（Codex TOML、Claude Code、Claude Desktop、通用 JSON）
- `backups/` — 遠端寫入/patch 前的本地自動備份目錄
- `import-mcp.ps1` — Windows PowerShell 一鍵匯入腳本

## 2. 目標環境事前準備（若跨電腦使用）

1. **Python 3.10+**（無需 `pip install` 任何套件）。
2. **PuTTY**（需有 `plink.exe` 與 `pscp.exe`，預設路徑 `C:\Program Files\PuTTY\`）。
   > TIPTOP AP Server (`10.10.10.10`) 為較舊的 RHEL 4 / OpenSSH 3.9p1，需使用 PuTTY 以支援舊式演算法。
3. **首次連線接受 SSH Host Key（重要！）**：
   MCP 以 `-batch` 非互動模式呼叫 `plink`，若該電腦或該 Windows 使用者從未連過 `10.10.10.10`，請先在終端機執行一次並輸入 `y` 儲存金鑰：
   ```powershell
   & "C:\Program Files\PuTTY\plink.exe" -ssh -pw tiptop tiptop@10.10.10.10 "echo ok"
   ```

## 3. 快速匯入（使用 PowerShell 自動腳本）

將整個 `tiptop-ap-mcp` 資料夾複製到目標位置（例如 `D:\Tools\tiptop-ap-mcp`），在資料夾內開啟 PowerShell 執行：

```powershell
# 同時匯入 Codex 與 Claude Code（含對應 Skill）
.\import-mcp.ps1 -Target all

# 或指定單一目標：codex / claude-code / claude-desktop
.\import-mcp.ps1 -Target codex
.\import-mcp.ps1 -Target claude-code
.\import-mcp.ps1 -Target claude-desktop

# 先預覽要修改的檔案與內容（不實際寫入）
.\import-mcp.ps1 -Target all -DryRun
```

腳本會自動偵測本機 `python.exe`、`plink.exe`、`pscp.exe` 路徑、在寫入前先備份原設定檔，並套用目前資料夾作為 `TIPTOP_BACKUP_DIR` 與腳本路徑。

---

## 4. 手動匯入各 AI 環境說明

若想手動設定，請將底下 `<EXPORT_DIR>` 替換為此資料夾的實際路徑（例如 `D:\Tools\tiptop-ap-mcp`）。

### 新版功能與選用環境變數（2026-12-18 更新）

- 新增 **`tiptop_query_sql`**（嚴格唯讀 Oracle `SELECT` / `WITH` 查詢，攔截寫入/DDL/PLSQL 與多語句，`ROWNUM <= limit`，`limit` 範圍 `1..500`；查 `topprod` 須明確傳入 `allow_prod=true`）。
- 支援選用的唯讀資料庫帳號環境變數（未設定時預設沿用 `fglprofile` 的 `ds` 設定）：
  - 通用：`TIPTOP_RO_USER`、`TIPTOP_RO_PASS`、`TIPTOP_RO_SRC`
  - 依環境覆寫：`TIPTOP_RO_USER_<ENV>`、`TIPTOP_RO_PASS_<ENV>`、`TIPTOP_RO_SRC_<ENV>`（`<ENV>` 為 `TOPTEST` / `TOPPROD` / `TOPSTD`）

### A. OpenAI Codex (Desktop / CLI)

編輯 `%USERPROFILE%\.codex\config.toml`，加入 `configs/codex.config.toml` 的內容：

```toml
[mcp_servers.tiptop-ap]
command = 'C:\Program Files\Python315\python.exe'
args = ['<EXPORT_DIR>\scripts\tiptop_mcp.py']
startup_timeout_sec = 30

[mcp_servers.tiptop-ap.env]
TIPTOP_HOST = "10.10.10.10"
TIPTOP_USER = "tiptop"
TIPTOP_PASS = "tiptop"
TIPTOP_DEFAULT_ENV = "toptest"
TIPTOP_PLINK = 'C:\Program Files\PuTTY\plink.exe'
TIPTOP_PSCP = 'C:\Program Files\PuTTY\pscp.exe'
TIPTOP_BACKUP_DIR = '<EXPORT_DIR>\backups'
```

儲存後重啟 Codex Desktop 或重新執行 `codex` CLI。
可選：將 `skill/SKILL.md` 與 `skill/references/tiptop_functions.md` 複製到 `%USERPROFILE%\.codex\skills\tiptop-4gl-dev\`（`import-mcp.ps1` 會自動安裝）。

### B. Claude Code (CLI / Desktop / IDE Extension)

- **方式一（專案層級，推薦）**：將 `configs/claude-code.mcp.json` 複製為專案根目錄的 `.mcp.json`（並替換 `<EXPORT_DIR>`）。
- **方式二（使用者全域 CLI 指令）**：
  ```powershell
  $exportDir = (Get-Location).Path
  $json = (@{
    type = "stdio"
    command = (Get-Command python).Source
    args = @("$exportDir\scripts\tiptop_mcp.py")
    env = @{
      TIPTOP_HOST = "10.10.10.10"
      TIPTOP_USER = "tiptop"
      TIPTOP_PASS = "tiptop"
      TIPTOP_DEFAULT_ENV = "toptest"
      TIPTOP_PLINK = "C:\Program Files\PuTTY\plink.exe"
      TIPTOP_PSCP = "C:\Program Files\PuTTY\pscp.exe"
      TIPTOP_BACKUP_DIR = "$exportDir\backups"
    }
  } | ConvertTo-Json -Compress)

  claude mcp add-json tiptop-ap $json --scope user
  ```
- **方式三（手動編輯全域設定）**：將 `configs/claude-code.mcp.json` 的 `tiptop-ap` 物件合併進 `%USERPROFILE%\.claude.json` 的 `mcpServers` 欄位。

可選：將 `skill/SKILL.md` 與 `skill/references/tiptop_functions.md` 複製到 `%USERPROFILE%\.claude\skills\tiptop-4gl-dev\`（`import-mcp.ps1` 會自動安裝）。

### C. Claude Desktop

編輯 `%APPDATA%\Claude\claude_desktop_config.json`，將 `configs/claude-desktop.json` 的 `tiptop-ap` 合併進 `mcpServers` 後重啟 Claude Desktop。

### D. Cursor / Windsurf / Antigravity

使用 `configs/generic-mcp.json` 的 `mcpServers` 結構貼入對應的 MCP 設定檔即可。

---

## 5. 匯入後驗證

1. **本機協定測試**（確認 Python 與腳本可正常回應 MCP JSON-RPC，應回傳 17 個 `tiptop_*` 工具，含 `tiptop_query_sql`）：
   ```powershell
   '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | python .\scripts\tiptop_mcp.py
   ```
2. **在 AI 工具內測試**：對 AI 下達「呼叫 `tiptop_info` 檢查 `toptest` 連線」，確認回傳 `HOST=tiptop-ap` 等環境資訊即表示成功。

## 6. 安全提醒

設定檔中包含 TIPTOP AP 主機連線帳號與密碼（`TIPTOP_USER` / `TIPTOP_PASS`），請勿將含密碼的設定檔提交至公開 Git 儲存庫或分享給未授權人員。
