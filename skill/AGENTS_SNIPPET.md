# TIPTOP ERP GP5.0 開發規則（可貼入專案 CLAUDE.md 或 AGENTS.md）

- **MCP 工具**：存取 TIPTOP AP Server (`10.10.10.10`) 一律優先使用 `tiptop-ap` MCP 工具（查詢 `tiptop_find_program` / `tiptop_grep_code` / `tiptop_read_file` / `tiptop_query_dict` / `tiptop_query_sql`；客製搬移與編修 `tiptop_copy_to_cust` / `tiptop_patch_file` / `tiptop_write_file` / `tiptop_lint_4gl`；編譯連結 `tiptop_compile_4gl` / `tiptop_link_42r` / `tiptop_compile_form` / `tiptop_compile_schema` / `tiptop_rebuild`）。
- **三區物理隔離**：預設使用 `toptest` 測試區；`topstd` 標準區**永久唯讀禁止修改**；`topprod` 正式區預設鎖定，除非使用者明確要求才可設定 `allow_prod=true`。
- **嚴禁直改 `$TOP`**：客製修改一律透過 `tiptop_copy_to_cust` 搬至 `$CUST`（`c*` 模組如 `cap`、`cpm`、`csf`、`clib`）後再編輯與編譯；預設禁止直接寫入或編譯 `/tiptop/`。
- **Schema 與相依性**：新增 `tc_` 表或 `ta_` 欄位後須執行 `tiptop_compile_schema`（`r.s2 ds`）；改共用副程式前須先用 `tiptop_query_dict(query_type="reverse_link")` 查明 `gal_file` 引用清單。
- **客製規範與備份**：寫入前自動下載本地備份並轉為 UTF-8 (無 BOM) + Unix LF (`\n`)，拒絕覆寫非 UTF-8 檔；程式碼須遵守 3 空白縮排、禁用 Tab 與 `{}` 註解、保留 `#--start--`/`--end----` 標記，可用 `tiptop_lint_4gl` 檢核。
