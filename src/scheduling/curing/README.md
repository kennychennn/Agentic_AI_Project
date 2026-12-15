# 硫化排程引擎

從專案根目錄執行。使用原始 ZIP 中的 Excel 工單、物料、人力與機台主檔。人工排程只供比較及最後保底，搜尋過程不讀人工班表或未來事件。此入口獨立於三線 Demo 和 Qwen。

## 第一次使用

建議使用 Python 3.12。以下把課程工具需要的套件放在專案自己的虛擬環境，已安裝相同套件可直接用原本的 Python。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r src/scheduling/curing/requirements.txt
```

## 五種企業策略試算

使用 [Agent 策略介面](Agent策略介面.md) 的獨立入口。支援靜態排程、單次事件重排，以及比較已檢核的班表。從專案根目錄試算 E03 急單可執行：

```bash
.venv/bin/python -m src.scheduling.curing.preview --strategy vip_first --event E03 --base outputs/curing/events_stable/E02.csv --seed 45 --iterations 120
```

下列舊版指令仍沿用原始目標，可供重現既有實驗。

## 產生三份班表

```bash
.venv/bin/python -m src.scheduling.curing --seed 42 --iterations 360
```

預設寫到 `outputs/curing/`。每次會更新同名結果。要保存另一輪實驗，兩個指令都指定相同的新目錄，例如 `--out outputs/curing/run2`。

| 檔案 | 用途 |
|---|---|
| manual.csv、greedy.csv、vns.csv | 人工、依交期貪婪法、多起點 VNS 的逐批班表 |
| *_orders.csv | 每張工單的數量、交期、完工與延遲 |
| *_kpi.json | 課程工具對輸出 CSV 的計分與違規清單 |
| comparison.json | 三方案比較、建議方案 selected、搜尋記錄 trace |

## 重排插單與異常

```bash
.venv/bin/python -m src.scheduling.curing.events --through 10 --iterations 120 --seed 42
```

先產生靜態班表，再由 selected 的班表出發。每一步都使用上一輪 CSV 作為 base，套用累計事件。只想看到第三個事件時，可改用 `--through 3`。以 `events_stable/history.json` 的有效步驟為準。每一步都會列出採用的策略、異動工單、凍結批次數和 KPI。

### 如何減少現場改單

保留原排程、局部修復及完整重排都會進入候選。局部修復保留故障時段兩側可用的批次，重新計算前後切換時間。急單會嘗試預留時段、釋放單台機器的空檔，物料延遲則另外嘗試釋放受影響的批次。依評分順序交給課程檢核器，採用第一份通過的排程。

預設先比較未排條數，再比較 A 級未準時張數。兩項都相同時，每異動一張既有工單算 1 點，未來 24 小時內受影響再加 1 點，每晚 12 小時算 1 點，每張未準時工單算 4 點。總點數越低越好。可用 `--change-budget 4` 調整每張未準時工單的點數，數字越大越偏向準時交貨。這是實驗設定，沒有金額單位。

加上 `--balanced` 會把 A 級未準時的代價設為一般工單的八倍，允許和異動數、延遲時數互換。結果存入 `events_balanced/`。兩種模式都先比較未排條數。

若目錄已有從同一份初始班表產生的舊版 `events/`，可以逐步比較。執行下列指令時請保留原始的 selected CSV，避免初始班表不一致。

```bash
.venv/bin/python -m src.scheduling.curing.comparison
.venv/bin/python -m src.scheduling.curing.events --balanced
.venv/bin/python -m src.scheduling.curing.comparison --balanced
```

各模式的 `comparison.csv` 會分開統計新增和既有工單。相對該版本的上一份班表，只要機台、批量、換線開始、生產起訖任一變動，該工單在本輪算一次。相同工單在多輪被調整會重複計入累計次數。近期異動只看真正變更的批次。

## 演算法與判讀

1. `course.py` 比對 ZIP 內檢核器的 SHA-256，在暫存目錄載入同一份課程資料及計分邏輯。匯出 CSV 後再由檢核器讀回，若有違規會中止並輸出原因。
2. `resources.py` 記錄模具和換模人員的占用區間，按班別限制運轉的不同機台數。物料在生產開始時一次扣足，提前插入工單也要保留未來已承諾的用量。
3. `decoder.py` 在相容機台尾端和空檔找位置。空檔插入須保留下一批原有的換線工時。依每模條數和標準週期計算生產時間，遇到產能不足時用二分搜尋找可排的最大批量，保留未排完數量。選機同時考慮延遲、完工時間、換線偏好與機型彈性。
4. `search.py` 建立交期、優先級、寬裕時間、短工時、模具族、稀缺程度等起始解。取前三組輪流搜尋。五種操作為提前工單、交換順位、集中同族工單、調整批量或換線偏好、局部打散。每次重新解碼，機台分配可隨之改變。改善時回到第一種操作，否則換下一種。重複候選會跳過，故 trace 筆數不等於迭代上限。
5. 依序最小化未排條數、A 級未準時張數、全部未準時張數、延遲總時數、換模次數、估計報廢公斤、換線分鐘。未排完計入未準時，課程工具的延遲時數只計已完成工單。每一級相同時才比較下一級。VNS 是啟發式，無全域最佳保證。
6. `events.py` 以換線開始時間判斷凍結，無換線則看生產開始。故障只保留已完成模次。若故障時連首模都沒完成，工具要求保留舊批次又不接受零數量，程式會停下指出衝突。模具剩餘負載達可用時間 80% 即嘗試優先排產。`stability.py` 負責局部修復、異動辨識和方案評分。

## 範圍

排程範圍為課程指定的硫化製程。使用主檔標準工時和結構化事件。成型、MES 工時校正、自然語言通報解析及網頁串接尚未納入。本模組沒有依賴舊版的 contracts.py 或本機未提交的 Demo 程式。
