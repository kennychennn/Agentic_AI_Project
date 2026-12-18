# Agentic AI｜輪胎硫化排程決策助理

<p align="center">
  <img src="https://raw.githubusercontent.com/kennychennn/Agentic_AI_Project/main/docs/favicon.svg" width="86" alt="輪胎智慧生產排程">
</p>

<p align="center">
  <a href="https://kennychennn.github.io/Agentic_AI_Project/"><img alt="開啟線上展示" src="https://img.shields.io/badge/Live_Demo-GitHub_Pages-3464da?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square">
  <img alt="Ollama 與 Qwen" src="https://img.shields.io/badge/Ollama-Qwen3.5-6843C4?style=flat-square">
  <img alt="Multi-start Greedy 與 VNS" src="https://img.shields.io/badge/Scheduling-Greedy_%2B_VNS-007567?style=flat-square">
</p>

> **急單插進來了，哪些訂單會晚交？如果想少換幾次模，又得犧牲多少交期？**

這是一個以輪胎硫化製程為例的 **Agentic AI 排程決策助理**。它能從現場訊息整理出需要確認的異常，根據排程引擎算出的班表比較不同做法，再分別告訴業務和產線哪些工單需要注意。最後由生管人員決定要採用哪份班表。

**[開啟線上展示](https://kennychennn.github.io/Agentic_AI_Project/) · [看急單案例](#急單插進來後怎麼選) · [本機執行](#本機執行) · [常見問題](#常見問題)**

## 這個助理能幫你做什麼？

- 📨 **讀懂現場通報**　從 LINE 或 Email 文字擷取機台、時間和數量，核對原文與主檔。遇到重複通報、更正訊息或資訊不足時，協助辨識哪些事件需要人工確認。
- 🏭 **試排不同班表**　排程引擎會檢查機台相容性、模具、人力、備料與停機時段，再安排每批輪胎的生產時間。
- ⚖️ **看清方案的代價**　同一筆急單可以用五種策略試排。助理根據實際結果比較準時張數、延遲時數、換模次數和既有工單的改動幅度。
- 📝 **替業務與現場整理不同摘要**　業務關心哪些交期需要重新確認，現場關心哪台機器、哪個時段要改。兩份草稿都來自同一組新舊班表。
- 🔎 **核對 AI 的說法**　程式會檢查模型提到的數字、工單與比較方向。若說明未通過檢查，就改用程式範本呈現結果。

## 急單插進來後怎麼選？

打開線上展示的「企業排程策略」，切換到 **E03 急單插單**。假設生管主管希望減少換模，業務則希望盡可能準時交貨，兩邊可以先看同一批 232 張工單的試算結果。

| 排程策略 | 準時工單 | 總延遲時數 | 換模次數 |
| --- | ---: | ---: | ---: |
| 優先保 A 級交期 | 216 | 1,840.8 | 121 |
| 交期和改單折衷 | 224 | 833.3 | 116 |
| 最多工單準時 | 224 | 833.3 | 116 |
| 減少換線及耗損 | 183 | 1,904.4 | 64 |
| 盡量不動明天的班 | 224 | 833.3 | 116 |

**少換 52 次模，代價是少了 41 張準時工單。** 這是「減少換線及耗損」相對於「交期和改單折衷」的結果。如果今天最在意交期，還可以從同樣準時 224 張的三個方案中，進一步比較哪些工單要改、明天的班表會受多少影響。

資料來自 [E03 五組試算存檔](https://github.com/kennychennn/Agentic_AI_Project/tree/main/outputs/curing/strategies/E03_45_120)，使用教學模擬資料、隨機種子 45、搜尋 120 次。策略名稱代表搜尋目標，實際表現以班表計算結果為準。

## Agent 和排程引擎怎麼合作？

```mermaid
flowchart TD
    A[現場訊息] --> B[AI 判讀通報並擷取欄位]
    B --> C{原文與主檔能否核對？}
    C -->|有疑問| D[交由人員補充或更正]
    D --> B
    C -->|核對通過| E[人員確認事件並選擇試算策略]
    E --> F[排程引擎安排機台與時段]
    F --> G[程式檢查限制並計算 KPI]
    G --> H[AI 說明方案差異並整理變更摘要]
    H --> I[生管人員決定是否採用]
```

目前訊息解析、策略試算與方案比較各有獨立入口。上圖呈現各模組的分工，現場人員仍需確認事件並啟動試算。網頁展示使用預先算好的企業班表與預錄的 Qwen 回覆。

### 排程引擎如何找出更好的班表？

1. **多起點貪婪法（Multi-start Greedy）** 用 11 種規則試排同一批工單，例如優先處理交期近、工時短或可用設備少的工單。
2. **解碼器（Decoder）** 依優先順序逐批尋找合適的機台與時段。若工單 3 只能等產線二空出來，工單 4 仍能利用產線一提前開工。
3. **變動鄰域搜尋（VNS）** 輪流改進排名前三的班表。每次嘗試調整順序、批量或機台選擇偏好，再重新排程和評分。搜尋結束後，保留試過的最佳結果。

詳見[硫化排程引擎](https://github.com/kennychennn/Agentic_AI_Project/tree/main/src/scheduling/curing)與 [Agent 策略介面](https://github.com/kennychennn/Agentic_AI_Project/blob/main/src/scheduling/curing/Agent策略介面.md)。

## 本機執行

建議使用 Python 3.12。以下指令適用於 macOS 或 Linux，請在同一個終端機依序執行。

```bash
git clone https://github.com/kennychennn/Agentic_AI_Project.git
cd Agentic_AI_Project
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 先看五種方案的比較

直接讀取 E03 存檔，用固定範本產生說明。這一步不需要下載模型。

```bash
python -m src.ai.options --no-model
```

### 讓本機 Qwen 撰寫說明

安裝並啟動 [Ollama](https://ollama.com/) 後，下載專案預設模型，再執行同一組比較。

```bash
ollama pull qwen3.5:9b-q4_K_M
python -m src.ai.options
```

預設連線位置為 `http://127.0.0.1:11434`。可透過 `AI_MODEL` 和 `AI_OLLAMA_URL` 更換模型或服務位置。

### 自己重排一次急單

以下指令從 E02 結束後的班表出發，分別試算五種策略，再用範本比較新結果。請選用尚未使用的執行名稱，例如 `E03_demo`。

```bash
python -m src.scheduling.curing.preview --strategy all --event E03 \
  --base outputs/curing/events_stable/E02.csv \
  --seed 45 --iterations 120 --run E03_demo
python -m src.ai.options --event E03 --folder outputs/curing/strategies/E03_demo --no-model
```

## 常見問題

**為什麼執行 `python main.py` 只看到幾張工單？**

`main.py` 保留了初版單線示範。要看完整的硫化案例，請執行上面的策略試算，或打開線上展示的「企業排程策略」。

**為什麼換了策略，數字卻一樣？**

不同目標可能找到相同班表，也可能只在部分指標上打平。可以繼續核對 A 級工單、改動張數與各機台的開工時間。

**為什麼重新跑 VNS，結果和存檔不同？**

原始靜態班表 `vns.csv` 是後續事件的共同起點。目前用相同參數重跑仍與這份舊存檔有差異。請將新結果輸出到獨立目錄，詳見 [PR #5 的重現紀錄](https://github.com/kennychennn/Agentic_AI_Project/pull/5)。

**AI 會直接改動工廠設備嗎？**

不會。這是使用模擬資料的課程專題，提供候選班表和決策依據，最終由人員確認。

## 團隊分工

| 模組 | 負責內容 |
| --- | --- |
| [資料與需求](https://github.com/kennychennn/Agentic_AI_Project/tree/main/data) | 整理工單、設備主檔、歷史生產紀錄與排程限制 |
| [排程最佳化](https://github.com/kennychennn/Agentic_AI_Project/tree/main/src/scheduling/curing) | 建立班表、比較策略、處理動態事件與計算 KPI |
| [生成式 AI](https://github.com/kennychennn/Agentic_AI_Project/tree/main/src/ai) | 解析現場通報、核對模型輸出、撰寫方案比較及變更摘要 |
| [介面與整合](https://github.com/kennychennn/Agentic_AI_Project/tree/main/src/ui) | 整合展示資料、呈現班表與互動式決策資訊 |
