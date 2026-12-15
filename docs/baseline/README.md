# 基準 KPI：現況人工排程

老師資料集裡的「現況人工排程」（依交期先後排出）用隨附的檢核工具評分後的結果。
之後的排程請用**同一支工具**評分，再和這裡的數字比較。

- 資料來源：`data/輪胎智慧生產排程.zip`（教學用模擬資料）
- 排程期間：2026-12-14 07:00 至 2026-12-28 07:00，24 台硫化機
- 量測日期：2026-12-15（Python 套件：pandas 3.1.2、openpyxl 3.1.5）
- **未套用**插單與異常事件 E01–E10

## 結果

| 指標 | 人工排程 |
|---|---|
| 違規數 | 0 |
| 準時率 | 80.87%（186／230 張） |
| A 級工單準時率 | 58.82%（10／17 張） |
| 延遲工單數 | 43 張 |
| 延遲總時數 | 1,337.7 小時 |
| 未排完 | 1 張（WO26120014，少 42 條） |
| 換模次數 | 145 次 |
| 換側板次數 | 6 次 |
| 換線總分鐘 | 25,260 分鐘 |
| 首模報廢（估計） | 293 條、3,311.8 kg |
| 硫化機稼動率 | 62.4% |

KPI 定義見壓縮檔內的 `資料集說明.md`。

## 檔案

- `manual_schedule_kpi.json`：檢核工具輸出的完整 KPI 與違規清單
- `manual_schedule_orders.csv`：每張工單的排程完工時間、狀態與延遲小時

這兩個檔案由工具產生，請不要手動修改。

## 如何重跑

在專案根目錄執行，解壓與套件都放在 repo 外：

```bash
WORK=$(mktemp -d)
python3 -m zipfile -e data/輪胎智慧生產排程.zip "$WORK/dataset"
python3 -m venv "$WORK/venv"
"$WORK/venv/bin/pip" install pandas==3.1.2 openpyxl==3.1.5
"$WORK/venv/bin/python" "$WORK/dataset/07_驗收工具/check_schedule.py" \
  "$WORK/dataset/02_工單與排程/現況人工排程_20261214-20261227.csv" \
  --json "$WORK/kpi.json" --orders-out "$WORK/orders.csv"
```

評估自己的排程時，把排程檔路徑換成自己的 CSV 即可。
