# AGENTS.md：專案說明與協作規則

本檔是全隊和所有 AI 助理（Claude Code、Codex、Copilot 等）共用的唯一規則來源。`CLAUDE.md` 只負責載入本檔，規則請寫在這裡。

## 專案簡介

輪胎智慧生產排程 AI 助理（課程專題、四人分工）。以少量**模擬**工單示範：

- 比較「依交期排序」與「考慮換線及延遲的搜尋排程」
- 計算換線時間、總延遲、班別內是否可完成
- 由 AI 模組用自然語言解釋排程理由（目前是規則模板，組員三之後接語言模型）
- 使用者確認後才採用新排程；程式**不會**連接或控制工廠設備

所有工單與產線資料都是教學用模擬資料。

## AI 助理開工前

1. 先讀完本檔，以及 `docs/四人分工與介面.md`。
2. 執行 `git fetch`、`git status`、`git branch --show-current`，然後：
   - **目前在 `main`** → 先提醒使用者，建議一個分支名稱，取得同意後 `git switch -c <分支>`（還沒 commit 的修改會一起帶過去）。**不要在 `main` 上 commit。**
   - 分支落後 `origin/main` → 提醒使用者先同步（`git pull --rebase origin main`），再開始改。
   - 工作區已有不是這次對話產生的未 commit 修改 → 先問使用者，不要自行 stash、reset、checkout 丟棄。
3. 確認這次要改的檔案屬於哪位組員（見下方「分工與模組邊界」）。要改到別人的模組或 `src/contracts.py`，先提醒使用者。

## 禁止事項（人和 AI 都一樣）

- 直接 commit 或 push 到 `main`；用 `--no-verify` 跳過檢查
- 對 `main` 執行 `git push --force`、刪除 `main`、改寫已推送到 `main` 的歷史（自己的功能分支可以用 `--force-with-lease`）
- 自行合併 PR、刪除別人的分支、關閉別人的 PR
- 沒有和負責人確認就修改別人的模組，或直接改 `src/contracts.py`
- commit `.env`、API key、token 或任何密鑰（**本 repo 是 public，一旦推上去就視為外流**，必須立刻作廢重發）
- 讓 AI 解釋文字自己編數字：說明裡的數字一律來自排程引擎的計算結果

## 分工與模組邊界

詳細介面約定以 `docs/四人分工與介面.md` 為準，摘要如下：

| 組員 | 負責範圍 | 可以獨立修改 | 對外介面 | 測試檔 |
|---|---|---|---|---|
| 1：資料與需求 | 排程規則、模擬案例、資料檢查 | `data/`、`src/data/` | `load_scenario(path) -> (orders, settings)` | `tests/test_data_loader.py` |
| 2：排程最佳化 | 基準法、可行性、搜尋演算法與指標 | `src/scheduling/`、`outputs/curing/` | `build_schedules(orders, settings) -> (baseline, proposed)`；硫化排程試算 `preview_curing_schedule(context, strategy=...)` | `tests/test_scheduling.py`、`tests/test_curing.py` |
| 3：生成式 AI | 自然語言輸入、排程說明、模型測試 | `src/ai/` | `explain(baseline, proposed) -> str` | `tests/test_ai_explainer.py`、`tests/test_ai_messages.py`、`tests/test_ai_summary.py`、`tests/test_ai_options.py`、`tests/test_ai_agent.py`、`tests/test_ai_reports.py` |
| 4：介面與整合 | 畫面、比較結果呈現、整合與 Demo | `src/ui/`、`main.py`、`docs/index.html`、`docs/agent.html`、`docs/demo-data.js` | 呼叫上述介面 | `tests/test_integration.py`、`tests/test_agent_server.py` |

- `src/contracts.py`（共用資料格式）只由組員四修改；其他人先在群組或 PR 提需求。
- 改介面（函式名稱、參數、回傳格式、`contracts.py` 的欄位）一定要在 PR 說明寫清楚，並標記受影響的組員。
- `tests/checks.py` 是共用的排程檢查工具，改動前先和組員二、四確認。

## 分支與 commit

- 分支名稱：`<類型>/<模組>-<簡短英文描述>`
  - 類型：`feat`（新功能）、`fix`（修錯）、`test`（只加測試）、`docs`（文件）、`chore`（環境、CI、雜務）
  - 模組：`data`、`scheduling`、`ai`、`ui`；跨模組或雜務可省略
  - 例：`feat/ai-llm-explainer`、`fix/scheduling-overlap`、`chore/ci-python-version`
- 一個分支只做一件事；合併後就刪掉，下一件事從最新的 `main` 再開新分支。
- commit 訊息第一行用中文寫「做了什麼」，空一行再寫「為什麼、怎麼驗證」；一個 commit 一件事。
- AI 協助產生的 commit 保留工具預設的 Co-Authored-By 署名。

## PR 流程

1. commit 前在本機跑測試（見下方），沒過不要開 PR。
2. `git push -u origin <分支>`，再用 `gh pr create` 或 GitHub 網頁開 PR，依 `.github/pull_request_template.md` 填寫。
3. **CI 全部綠燈**，且**至少一位其他組員核准**後才能合併；改到別人的模組時，要由該模組負責人核准。
4. 合併方式一律 **Squash and merge**，合併後刪除分支，讓 `main` 每個 commit 都是一次完整、測過的版本。
5. 開始一件會改很多檔案的工作前，先開 Draft PR 或在群組講一聲，避免兩人同時大改同一個檔案。
6. AI 可以開 PR、回覆 review、修 CI；**合併要等使用者明確下指令**。
7. 規則、分工、資料夾結構有變動時，在同一個 PR 裡更新本檔。

## 測試與驗收指標

`main.py` 只用 Python 標準函式庫。硫化排程和它的測試需要 `requirements.txt` 的套件（pandas 3 需要 Python 3.11 以上）。測試用內建的 `unittest`：

```bash
python3 -m pip install -r requirements.txt       # 第一次執行前，建議先建立 .venv
python3 -m unittest discover -s tests -t . -v   # 全部測試
python3 main.py                                  # 整合冒煙測試
```

CI（`.github/workflows/ci.yml`）每次 push 和開 PR 都會跑同樣的檢查，另外會擋下密鑰檔。

`docs/四人分工與介面.md` 的「第一版驗收指標」對應到下列測試；**新功能要附上對應測試，修錯要先寫一個會失敗的測試再修**：

| 驗收指標 | 測試 |
|---|---|
| 每張工單恰好排一次、產線時間不重疊 | `test_scheduling.py`、`test_integration.py`（`tests/checks.py`） |
| 不會在備料完成前開工 | 同上，另有晚備料的情境 |
| 排程計入規格切換所需時間 | 同上 |
| 能比較換線時間、總延遲及班別可行性 | `test_scheduling.py` |
| 硫化班表通過課程檢核器（0 違規），存檔 KPI 與班表一致 | `test_curing.py` |
| AI 解釋中的數字必須來自程式計算結果 | `test_ai_explainer.py`、`test_ai_agent.py` |
| 使用者能看見建議並自行決定是否採用 | `test_integration.py`、`test_ai_agent.py` |

## 密鑰與套件

- 密鑰放 `.env`（已在 `.gitignore`），絕對不要 commit；GitHub Actions 要用時放 Repository Secrets。
- 新增第三方套件時寫進 `requirements.txt` 並固定版本，同一個 PR 更新 CI 的安裝步驟。
- CI 使用 Python 3.13；程式請相容 3.10 以上（`src/scheduling/curing/` 因 pandas 3 需 3.11 以上）。

## 資料夾結構

```
.
├── AGENTS.md                 # 本檔：專案說明與協作規則（唯一來源）
├── CLAUDE.md                 # 只負責讓 Claude Code 載入本檔
├── DEMO.md                   # 期末發表的 Agent 操作步驟與講稿
├── main.py                   # 組員四：整合入口
├── data/scenario.json        # 組員一：模擬工單與產線設定
├── docs/
│   ├── 四人分工與介面.md      # 分工、介面約定、驗收指標
│   ├── baseline/             # 人工排程的基準 KPI（比較排程改善幅度用）
│   ├── index.html            # 組員四：多產線排程展示介面（靜態網頁）
│   ├── agent.html            # 組員三、四：排程 Agent 對話頁，需在本機啟動（見 README）
│   └── demo-data.js          # 展示介面用的模擬資料
├── src/
│   ├── contracts.py          # 共用資料格式（只由組員四修改）
│   ├── data/                 # 組員一：讀取與檢查資料
│   ├── scheduling/           # 組員二：排程引擎（curing/ 為硫化排程）
│   ├── ai/                   # 組員三：訊息解析、排程說明、變更摘要、方案比較、Agent 對話
│   └── ui/                   # 組員四：畫面呈現
├── outputs/curing/           # 組員二：硫化排程的班表、KPI 與重排紀錄（程式產生，勿手改）
├── tests/                    # 驗收測試（每個模組一個測試檔）
└── .github/                  # CI 與 PR 模板
```

## 待辦（協作設定）

- [ ] repo 擁有者在 GitHub 開啟 `main` 的 Ruleset：禁止刪除與 force push、必須走 PR、至少 1 人核准、CI 必須通過、只允許 Squash merge
- [ ] 邀請另外兩位組員成為協作者，再加上 `.github/CODEOWNERS` 讓各模組自動指派負責人 review
- [ ] 視需要加入本機 git hook（`.githooks/`），在 commit 前提早擋下 `main` 上的 commit 與密鑰
