# TIPTOP MCP 匯入說明（Codex / Claude Code / Antigravity）

需求：Windows 10/11、Python 3.10 以上、PuTTY（`plink.exe`）、Git for Windows，並可連到 AP 主機 `10.10.10.10 (tiptop-ap)`。
本套件**不含密碼**，每個人要設定自己的。

## 安裝

1. 解壓縮或 `git clone https://github.com/wcworkcamp-prog/tiptop-gp-mcp.git` 到固定的本機資料夾，例如 `D:\Tools\tiptop-mcp`。匯入後不要搬移；若搬移，請重做步驟 5。
2. 在該資料夾開啟 PowerShell，設定 SSH 密碼（以 DPAPI 加密，只有自己的 Windows 帳號能解開）：
   ```powershell
   python tiptop.py setup
   ```
   套件內的主機 `10.10.10.10` 與帳號密碼（`tiptop` / `tiptop`）皆為範例佔位值，請先在 `tiptop.config.json` 的 `host`（及 `user`）填入實際 AP 主機，再用 `setup` 設定自己的密碼。
3. 如果 `tiptop.config.json` 的 `hostkey` 是空白，第一次要先確認主機金鑰（已有值就跳過）：
   ```powershell
   & "C:\Program Files\PuTTY\plink.exe" -ssh tiptop@10.10.10.10 exit
   ```
   先向主機管理者核對畫面上的指紋，正確再輸入 `y` 儲存，然後輸入密碼。
   建議把 `SHA256:...` 指紋填入 `hostkey`，之後主機金鑰若不同就會拒絕連線。
4. 測試連線：
   ```powershell
   python tiptop.py info
   ```
5. **先關閉要匯入的 AI 程式**，再執行匯入（`all` 會匯入本機找到的 agent）：
   ```powershell
   python tiptop.py install all --dry-run
   python tiptop.py install all
   ```
   也可只指定其中幾個：`python tiptop.py install codex antigravity`
6. 重新開啟 AI 程式，輸入「用 tiptop 的 info 工具檢查連線」確認。

建議直接用該 AI **開啟這個資料夾**工作：程式會下載到這裡的 `work\`，有些 agent 不能修改工作資料夾以外的檔案。

## 匯入程式會修改的檔案（在使用者資料夾 `%USERPROFILE%` 下）

| Agent | MCP 設定 | Skill |
|---|---|---|
| Codex | `.codex\config.toml` | `.codex\skills\tiptop-4gl\` |
| Claude Code | `.claude.json` | `.claude\skills\tiptop-4gl\` |
| Antigravity | `.gemini\config\mcp_config.json` | `.gemini\config\skills\tiptop-4gl\` |

原檔會先備份成 `<檔名>.bak.<時間>`，其他設定不會變動。可以重複執行。

## 其他支援 stdio MCP 的程式

執行 `python tiptop.py install --print`，把輸出的 JSON 貼到該程式的 MCP 設定。

## 注意

- 若出現舊版 `tiptop-ap` 或 `tiptop-4gl-dev` skill 的警告，請在該 AI 裡停用或移除。兩套並存時，AI 可能用舊工具直接覆蓋別人的修改。
- 只有 `toptest` 可以寫入，請勿修改 `tiptop.config.json` 的 `writable`。
- 同一台電腦的多個 agent 共用 `work\`，請不要同時用兩個 agent 改同一支程式。
- 更新版本：把新檔案覆蓋到同一資料夾，再執行一次步驟 5。`work\`、`backups\`、`logs\` 會保留。
- 移除：刪除上表設定檔中的 `tiptop` 項目與 `tiptop-4gl` 資料夾。
