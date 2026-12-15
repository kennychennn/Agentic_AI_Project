# 硫化排程與 Agent 串接 v1

組員三負責辨認偏好與說明取捨，組員二提供試算與比較。組員四在應用端綁定已確認的資料版本、當前事件、事件前班表。共用 contracts.py、舊 Demo、模型與 UI 均未接線。此工具只產生試算結果，沒有發布功能。

## 組員三可以直接使用

在專案根目錄使用 Python 3.12 與本目錄 requirements.txt。模型只能傳 [strategy.schema.json](strategy.schema.json) 中的一個策略代號。context 由應用端建立，請勿讓模型指定檔案、權重或搜尋預算。

```python
from pathlib import Path
from src.scheduling.curing.preview import (
    PreviewContext, preview_curing_schedule, recommend_previews,
)

ctx = PreviewContext(
    event="E03", base=Path("outputs/curing/events_stable/E02.csv"),
    seed=45, iterations=120,
)

def preview_tool(**arguments):
    return preview_curing_schedule(ctx, **arguments)

result = preview_tool(strategy="vip_first")
if result["status"] == "ok":
    print(result["kpi"], result.get("event_order"))
else:
    print(result["message"])
```

- 純靜態排程傳 `PreviewContext(seed=42, iterations=360)`。預設以課程人工班表為基準。事件 E01～E10 必須提供前一版 CSV，系統會載入截至該事件的資料並凍結已開始批次。應用端須確認版本正確，前一階段檢核通過仍不能證明該 CSV 已獲現場核准。
- 預設只回傳字典。若要保留班表，由應用端指定新 `run` 名稱，例如 `run="demo_01"`。輸出位於 `outputs/curing/strategies/<run>/<strategy>/`，已有同名結果時拒絕覆寫。source 是輸出 CSV 相對路徑。requires_confirmation 表示仍須人工確認。
- 對照多份結果可傳 `recommend_previews(results)`，results 是同一事件、相同資料和基準班表下各策略的成功回傳值，每個策略一份。讀取 `report["selected"][使用者偏好]` 得到產生推薦班表的策略，再取那份結果的 KPI。模型只能選偏好，試算結果由程式傳給比較函式。若只算一份，請勿宣稱優於其他策略。
- [agent_examples.json](agent_examples.json) 提供五組真實 E03 請求和回應。可離線開發，展示時標註歷史試算。status 非 ok 時停止推薦並顯示 message。invalid_strategy 代表策略錯誤或夾帶額外參數，missing_context 或 invalid_context 代表資料不足或不相容，no_valid_candidate 代表本輪找不到合規解，output_exists 代表輸出已存在。

## 五種策略

| 代號 | 使用者語意 | 候選班表比較順序 |
|---|---|---|
| vip_first | 優先保 A 級交期 | A 級未準時張數 → 綜合分數 |
| balanced | 在交期和改單間折衷 | 綜合分數 → A 級未準時張數 |
| delivery_first | 讓最多工單準時 | 全部未準時張數 → 總延遲時數 → A 級未準時張數 |
| cost_first | 優先減少換線及耗損 | 換線分鐘 → 首模報廢估計公斤 → 換模次數 → 綜合分數 |
| stability_first | 盡量別動明天的班 | 24 小時內異動張數 → 全部既有工單異動張數 → 綜合分數 |

先比較未排產條數，越少越好。再按表中順序逐項最小化。VNS 初始解排序、每輪接受判斷、修復方案挑選及跨策略比較使用相同的偏好規則。結果交給課程檢核器，違規即跳過。五種搜尋各自探索，起始規則、種子與迭代上限一致也可能走到不同班表。evaluated 包含初始解並排除重複嘗試。

沿用 change_budget=4。綜合分數 = 4 ×（全部未準時張數 + 7 × A 級未準時張數）+ 既有異動張數 + 近期異動張數 + 延遲總時數 / 12。A 級已包含在全部工單，合計按八倍計。近期異動為既有異動的子集。評分點數不代表金額。cost_first 僅使用製造成本的替代指標，沒有單價時不能宣稱省了多少錢。

## Agent 的判斷與回覆

- 「A 級優先，其他可以改」選 vip_first。「交期跟改單都要顧」選 balanced。
- 「排好一點」先問最在意什麼。「優先保 A 級，但一張都不能動」含硬性限制，先釐清是否可放寬。不可自行把禁止改單解釋成盡量少改。
- 沒有確認客戶等級時，先問重要客戶是否對應 A 級。新增急單、修改交期屬資料異動，必須先由應用端提供確認過的事件。
- 成功時讀取 response.kpi 的原始中文欄位。準時率為 0 到 1，顯示百分比時乘 100。modified_count 為本輪變動的既有工單，imminent_count 是其中未來 24 小時受影響的張數，added_count 另計。method 是實際採用的修復方法，strategy 是使用者偏好。歷史檔的 strategy 要映射到 method。
- 優先報告未排產條數、A 級及整體準時率、改單影響，最後詢問是否採用。零違規仍可能有缺量或延遲。僅在取得兩份可比結果時說明差值，由程式計算數字。
- 若回傳 event_order，先說明本次事件涉及的工單能否準時。狀態為未排完時，最後一批結束時間不能當成整張工單完工時間。a_missed 包含未排完或逾期的 A 級工單。
- 只有人員確認後才能由外部系統採用。若事件或班表版本已變動，請重新試算。

## 實際比較

使用下列指令可重跑兩組案例。省略 --run 只輸出 JSON。存檔時分別使用新的名稱，all 會另存 comparison.json 和 recommendations.json。若只要單一策略，把 all 換成策略代號。

```bash
python -m src.scheduling.curing.preview --strategy all --seed 42 --iterations 360 --run static_demo
python -m src.scheduling.curing.preview --strategy all --event E03 --base outputs/curing/events_stable/E02.csv --seed 45 --iterations 120 --run event_demo
```

### 靜態排程

[五份原始結果](../../../outputs/curing/strategies/static_42_360/comparison.json) 的 230 張工單都排完，違規數均為 0。

| 搜尋策略 | 準時張數 | A 級準時率 | 總延遲小時 | 換線分鐘 |
|---|---:|---:|---:|---:|
| vip_first | 225 | 94.12% | 126.2 | 22,545 |
| balanced | 225 | 94.12% | 126.2 | 22,545 |
| delivery_first | 224 | 88.24% | 244.4 | 20,070 |
| cost_first | 171 | 70.59% | 2,608.3 | 10,365 |
| stability_first | 220 | 88.24% | 330.9 | 19,575 |

交期優先單獨搜尋得到 224 張準時。比較五份結果後，[推薦清單](../../../outputs/curing/strategies/static_42_360/recommendations.json) 對交期優先需求選用 balanced 產出的 225 張準時班表。此處是候選中表現最佳，無全域最佳保證。

### E03 急單 WO2612R002

[五份原始結果](../../../outputs/curing/strategies/E03_45_120/comparison.json) 從同一份 E02 班表出發，各自完成 232 張、39,600 條，違規數均為 0。急單交期為 12 月 18 日下午 3 點。

| 搜尋策略 | 整體準時率 | A 級準時率 | 既有異動（其中近期） | 急單延遲小時 | 全部延遲小時 |
|---|---:|---:|---:|---:|---:|
| vip_first | 93.10% | 89.47% | 12（4） | 0 | 1,840.8 |
| balanced | 96.55% | 84.21% | 0（0） | 229.9 | 833.3 |
| delivery_first | 96.55% | 84.21% | 0（0） | 229.9 | 833.3 |
| cost_first | 78.88% | 68.42% | 209（56） | 78 | 1,904.4 |
| stability_first | 96.55% | 84.21% | 0（0） | 229.9 | 833.3 |

A 級優先在 12 月 18 日上午 8 點 30 分完成急單。與平衡方案相比，多一張 A 級準時，整體少八張準時。與舊版 events_stable/E03 比較，異動從 208 張降至 12 張，但總延遲由 513.9 上升到 1,840.8 小時。若主管在意總延遲，應揭露這項代價。以上都是事件當下的班表，沒有套用 E04 以後的資訊。
