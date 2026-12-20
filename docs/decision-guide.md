# M Factory 排程決策助理

本機課程示範，使用既有硫化班表與暫存試算。採用按鈕只記錄該瀏覽器的模擬主管決策，沒有真實身分驗證，也不會下令生產。只限可信任的本機使用者。

## 安裝、資料與啟動

使用 Python 3.11 以上，驗收版本為 3.13.9。於專案根目錄執行以下命令。Windows 可將 .venv/bin/python 改用 .venv\Scripts\python.exe。

~~~bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B joint_trial.py
~~~

開啟 http://127.0.0.1:8350/agent.html 。預設只有 Python，無需 Ollama 或 GPU。可用 --port 改用空閒的本機連接埠。連接埠忙碌時不會接管其他程序。按 Ctrl+C 關閉，暫存試算及模擬決策隨程序結束消失。保留原本的 main.py、靜態報表，以及 python -m src.ui.agent_server 入口。舊服務搭配原本對話頁，新服務在同一路徑回傳 docs/decision.html，兩者請勿混用。

requirements.txt 鎖定 pandas 3.1.2 與 openpyxl 3.1.5。課程檢核器需要這兩個套件。資料均沿用專案既有檔案，應取得課程資料使用權限。勿上傳額外的內部資料、服務紀錄、匯出或模型權重。以 Git 核對 data、outputs 皆無本機修改。基準版追蹤 149 個 outputs，包含 outputs/curing/manual.csv、strategies/static_42_360、strategies/E03_45_120 下的排程、工單及 KPI。另需 data/輪胎智慧生產排程.zip 內的教師程式與資料。缺檔請從同版本且獲授權的完整 checkout 還原，勿混用其他版本的 KPI。

~~~bash
git status --short -- data outputs
git ls-files outputs
.venv/bin/python -B -m unittest -v tests.test_release_agent tests.test_ui_decision_engine
~~~

### 選用本機模型

只在已獲授權、有相容 Ollama 服務並已備妥 qwen3.5:9b-q4_K_M 時啟用。目標固定為 http://127.0.0.1:11434 ，不會自動下載、啟動或重啟 Ollama。CPU 執行可能超時，GPU 可用性、記憶體和指定裝置由服務管理者確認。用戶端的環境變數不能替已在執行的服務指定 GPU。

~~~bash
MFACTORY_QWEN=authorized .venv/bin/python -B joint_trial.py --ollama --authorized-qwen
~~~

以上兩項開關只表達啟用意圖，不能替代管理者授權。設定僅供這個程序使用。模型設定為 8192 context、temperature 0、seed 42、單次逾時 45 秒。啟用時有一次連線探測。探測失敗會有提示，模型路徑仍可能嘗試連線。需要保證零呼叫時請關閉後用預設模式啟動。

## 架構與資料流

joint_trial.py 綁定 loopback，沿用 src/ui/agent_server.py 的 Session 與序列處理。decision_bridge.JointAgent 串接 decision_routes、decision_intent、decision_requirements、decision_engine 與 decision_adapter。decision_facts 從同場景同版本的已檢核班表投影，decision_response 組句，decision_completeness、decision_semantic_guard 做完整性與語意防護。新服務的 POST 需帶最新 seq，逾期回 409。ask 以 NDJSON 傳回步驟、可見回覆及最後 sync，event 切換場景，dismiss 撤回澄清，adopt、cancel 由畫面確認與撤回。下載核對當前情境、版本、方案與已核准的班表雜湊。未提供共享身分管理或長期儲存。

- Python 執行限制篩選、數據計算、唯讀查詢、策略排序、採用防護及事件檢核。成本優先、VIP 優先、平衡策略、交期優先、穩定優先分別考量換線等成本、重要工單、多項取捨、交期和既有工單調整。人工班表只作初始比較基準。
- 模型可在支援的問法選工具、生成策略比較摘要、解釋取捨與風險。精確運算、已辨識的複合查詢可以完全由 Python 處理。模型未直接取得採用權。串流只先顯示處理步驟，答案經過驗證才顯示。可恢復的生成錯誤最多再試一次，仍不合格則改用規則或安全提示。核對畫面的回答來源、模型參與、Python 補充和資料來源。Python 補充不能算成模型原答完整。
- 整體準時率為準時工單數除以全部工單數，A 級只用 A 級母體。延遲張數為總數減準時數，零樣本不能計算比率。排名只含五種正式策略，同分並列，下一名跳號。換線總分鐘除以 60 得小時，節省率以基準的總分鐘為分母，基準為零時不報相對率。準時率差用百分點。篩選使用原始分數，畫面百分率僅供顯示。班表觀察無法單獨證明因果。
- START 與 E03 使用預存結果。事件試算以同一 Session 明確確認的父表為基準，由 Planner(iterations=0) 執行、保留凍結批次、核對教師檢查及前後影響。結果只在暫存目錄，不自動採用新表。這個入口不會執行大規模搜尋。

## 驗證與常見問題

~~~bash
.venv/bin/python -B -m unittest discover -s tests -t . -v
.venv/bin/python -B main.py
~~~

離線決策頁可直接查詢「成本優先的 A 級延遲幾張，換線幾小時？」。調整限制時可問「整體準時率至少 97%，在符合條件的方案中選擇換線時間最短的方案」，接著問「再提高到 97.5% 還有幾個方案？」。詳見展示流程。

受控研究入口 8357 已由 Mac Chrome 完成兩輪實測，每輪包含 57 項 ComparisonTest 及 15 題決策問答。當時使用 Python 模式。後續修正針對模型生成說明及驗證，未改動該頁面的 JavaScript。候選產品 8350 已在乾淨副本完成 Python 模式 HTTP 展示與 15 項 Socket 測試。8350 實際瀏覽器尚未驗證，Chrome 類別若 skipped 仍須另列。模型啟用後也可能由 Python 單獨回答，請依每輪標示判斷。

對於風險追問，模型可提出需要核對的等待機制。正式資料未記載人工排程的偏好，也不能由整體準時率推斷某張急單已經逾期。系統會檢核模型文字，必要時重試一次或改用 Python 備援。卡片補上的正式數字不計入模型原答。

- 409 時重新整理並確認同一 Session 的最新狀態。不同實驗使用不同瀏覽器設定檔，分頁可能共用狀態。
- 97.83% 顯示相同仍可能無合格方案，因為 225/230 低於精確門檻。先核對原始分數與場景。
- 無法採用請先預覽符合限制的方案，完成待確認事項。若更動條件，重新確認資格。只提供時間資料時無法推論換線次數。
- 同一句重複指定停機時長可能要求澄清，請只描述一次。其他口語變體及不完整資訊仍可能需重述。模型服務失敗時改用 Python 模式，不任意重啟共用服務。
- 網站為本機教學工具。未核准對外分享、正式部署或輸入機密工廠資料。

[課堂展示流程](decision-demo.md)
