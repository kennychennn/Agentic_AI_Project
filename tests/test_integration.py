"""組員四：整合測試，用專案內的真實模擬案例把四個模組串起來跑。"""
import json
import shutil
import subprocess
import tempfile
from html import unescape
import sys
import unittest
from pathlib import Path

from src.ai.explainer import explain
from src.data.loader import load_scenario
from src.scheduling.engine import build_schedules
from tests.checks import assert_valid_schedule

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_PATH = PROJECT_ROOT / "data" / "scenario.json"


class PipelineTest(unittest.TestCase):
    def test_project_scenario_passes_acceptance_checks(self):
        orders, settings = load_scenario(SCENARIO_PATH)
        baseline, proposed = build_schedules(orders, settings)
        assert_valid_schedule(self, baseline, orders, settings)
        assert_valid_schedule(self, proposed, orders, settings)
        self.assertTrue(proposed.feasible)
        self.assertIsInstance(explain(baseline, proposed), str)


class MainScriptTest(unittest.TestCase):
    def test_main_runs_and_leaves_decision_to_user(self):
        completed = subprocess.run(
            [sys.executable, "main.py"], cwd=PROJECT_ROOT,
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        output = completed.stdout
        # 指標：能比較基準與建議排程
        self.assertIn("依交期排序", output)
        self.assertIn("搜尋排程", output)
        self.assertIn("AI 排程說明", output)
        # 指標：使用者能看見建議並自行決定是否採用
        self.assertIn("需由現場人員確認", output)


class ComparisonTest(unittest.TestCase):
    """在獨立本機頁面執行 Chrome。異常資料僅注入臨時頁面。"""

    @classmethod
    def setUpClass(cls):
        cls.chrome = (shutil.which("google-chrome") or shutil.which("chromium")
                      or shutil.which("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
        if not cls.chrome:
            raise unittest.SkipTest("未找到 Chrome 或 Chromium")
        cls.docs = PROJECT_ROOT / "docs"
        cls.normal = cls.view()

    @classmethod
    def view(cls, mutation="", action=""):
        html = (cls.docs / "index.html").read_text(encoding="utf-8")
        inject = """<script>
        const errors = [];
        addEventListener('error', e => errors.push(e.message));
        const x = M_FACTORY_DEMO.plans;
        """ + mutation + "</script>"
        tag = '<script src="./demo-data.js"></script>'
        html = html.replace(tag, tag + inject)
        probe = """
        <script>
        const q = s => document.querySelector(s), click = s => q(s).click();
        const input = (s,v) => {q(s).value=v; q(s).dispatchEvent(new Event('input'))};
        const count = s => document.querySelectorAll(s).length;
        const tab = id => click('[data-plan="'+id+'"]');
        const step = id => click('[data-step="'+id+'"]');
        const record = {};
        """ + action + """
        if (!q('#question').disabled) {
          input('#question','比較方案'); q('#askForm').requestSubmit();
        }
        document.body.textContent = JSON.stringify({
          errors, record, cards:q('#kpis').textContent+q('#timing').textContent, answer:q('#chat').textContent,
          summary:q('#compareTable').textContent, selected:q('[data-plan][aria-pressed=true]')?.dataset.plan,
          disabled:[...document.querySelectorAll('[data-plan]:disabled')].map(e=>e.dataset.plan),
          rows:count('#orderTable tbody tr'), bars:count('#gantt .bar'), lanes:count('.lane'),
          failed:q('#failure').textContent, exportDisabled:q('#exportCsv').disabled && q('#seven').disabled
        });
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "index.html"
            shutil.copyfile(cls.docs / "demo-data.js", page.with_name("demo-data.js"))
            page.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
            result = subprocess.run(
                [cls.chrome, "--headless", "--disable-background-networking", "--no-first-run",
                 f"--user-data-dir={tmp}/profile", "--dump-dom", page.as_uri()],
                capture_output=True, text=True, encoding="utf-8", timeout=45, check=True)
        data = json.loads(unescape(result.stdout.split("<body>", 1)[1].split("</body>", 1)[0]))
        if data["errors"]:
            raise AssertionError(data["errors"])
        return data

    def check(self, view, *values):
        for area in ("cards", "summary", "answer"):
            for value in values:
                self.assertIn(value, view[area], area)
            self.assertNotRegex(view[area], r"NaN|undefined|Infinity|null|abc|∞|(提前|減少|節省)\s*-")

    def test_01_suggested(self):
        v = self.normal
        self.assertEqual((v["selected"], v["rows"], v["lanes"], v["bars"]), ("vns", 230, 24, 576))
        self.check(v, "減少 4,425 分鐘", "提升 16.96 個百分點", "減少 28 次", "提前 1,007 分鐘")
        self.assertIn("0 條", v["cards"])

    def test_02_baseline(self):
        v = self.view(action="tab('manual')")
        self.assertIn("25,260 分鐘", v["cards"])
        self.check(v, "減少 4,425 分鐘", "減少 1,147.6 小時")

    def test_03_equal(self):
        self.check(self.view("x.vns.kpi={...x.manual.kpi}"), "無差異")

    def test_04_longer_setup(self):
        self.check(self.view("x.vns.kpi.換線總分鐘=x.manual.kpi.換線總分鐘+17"), "增加 17 分鐘")

    def test_05_later_finish(self):
        v = self.view("x.vns.kpi.延遲總時數=x.manual.kpi.延遲總時數+6;x.vns.batches[0][5]=20580")
        self.check(v, "增加 6 小時", "延後 8 分鐘")

    def test_06_switch_repeatedly(self):
        v = self.view(action="tab('manual');tab('greedy');record.g=q('#kpis').textContent;tab('manual');tab('vns')")
        self.assertIn("94.35%", v["record"]["g"])
        self.assertEqual(v["cards"], self.normal["cards"])

    def gap(self, mutation):
        v = self.view(mutation)
        self.check(v, "資料不足，無法比較", "減少 1,147.6 小時")
        self.assertIn("—", v["cards"])
        self.assertNotIn("減少 4,425 分鐘", v["cards"])

    def test_07_missing_setup(self):
        self.gap("delete x.vns.kpi.換線總分鐘")

    def test_08_null_setup(self):
        self.gap("x.vns.kpi.換線總分鐘=null")

    def test_09_invalid_setup(self):
        for value in ("'abc'", "''", "NaN", "Infinity"):
            with self.subTest(value=value):
                self.gap(f"x.vns.kpi.換線總分鐘={value}")

    def single(self, missing, selected, bars):
        v = self.view(f"delete x.{missing}")
        self.assertEqual((v["disabled"], v["selected"], v["rows"], v["bars"]), ([missing], selected, 230, bars))
        self.assertFalse(v["exportDisabled"])
        self.check(v, "資料不足，無法比較")

    def test_10_missing_baseline(self):
        self.single("manual", "vns", 576)

    def test_11_missing_heuristic(self):
        self.single("vns", "manual", 297)

    def test_12_missing_metrics(self):
        v = self.view("delete x.manual.kpi", "tab('manual')")
        self.assertEqual(v["rows"], 230)
        self.check(v, "資料不足，無法比較")

    def test_13_null_finish(self):
        self.check(self.view("x.vns.kpi.延遲總時數=null"), "資料不足，無法比較", "減少 4,425 分鐘")

    def test_14_no_plans(self):
        v = self.view("M_FACTORY_DEMO.plans={}")
        self.assertTrue(v["failed"] and v["exportDisabled"])
        self.assertEqual((len(v["disabled"]), v["rows"], v["bars"]), (3, 0, 0))

    def test_incomplete(self):
        v = self.view(action="""tab('manual');input('#show','unfinished');input('#search','WO26120014');
            record.row=q('#orderTable').innerText;click('[data-pick]');record.info=q('#detail').innerText""")
        self.assertEqual(v["rows"], 1)
        self.assertIn("42 條", v["record"]["row"])
        self.assertNotIn("06:52", v["record"]["row"])
        self.assertIn("最後已排批次", v["record"]["info"])

    def test_events(self):
        v = self.view(action="""step('E01');record.one=q('#orderTable tbody').rows.length;
          step('E02');record.two=q('#eventTitle').textContent;record.stops=count('#gantt .stop');
          step('E03');record.options=count('[data-adopt]');record.ai=q('#draft').textContent;
          click('[data-adopt]'); click('#confirmNo');record.rejected=q('#compareTable').textContent;
          click('[data-adopt]');click('#confirmYes');""")
        r = v["record"]
        self.assertEqual((r["one"], r["options"]), (231, 4))
        self.assertIn("C12", r["two"])
        self.assertGreater(r["stops"], 0)
        self.assertIn("預錄", r["ai"])
        self.assertIn("已拒絕", r["rejected"])
        self.assertIn("已採用", v["summary"])

    def test_missing_last_batch(self):
        v = self.view("x.vns.batches[0][5]=NaN")
        self.check(v, "資料不足，無法比較", "減少 4,425 分鐘")

    def test_csv_buttons(self):
        # 攔截瀏覽器實際交給下載連結的 Blob 內容，不改寫正式檔。
        v = self.view(action="""
          const RealBlob = window.Blob;
          window.Blob = class extends RealBlob {
            constructor(parts, opts) {
              super(parts, opts);
              const lines = parts[0].trim().split(/\\r?\\n/);
              record[lines[0].split(',').length] = [lines[0].replaceAll('"',''), lines.length-1];
            }
          };
          HTMLAnchorElement.prototype.click = () => {};
          click('#seven'); click('#exportCsv');
        """)
        self.assertEqual(v["record"]["7"], ["機台,工單編號,料號,數量,換線開始,生產開始,生產結束", 576])
        self.assertEqual(v["record"]["12"][1], 576)

    def test_midnight(self):
        v = self.view(action="""const bar=q('#gantt [data-key="C01,WO26120186,80,,1280,1840"].bar');
            record.left=parseFloat(bar.style.left);record.width=parseFloat(bar.style.width)""")
        self.assertAlmostEqual(v["record"]["left"], 100*(1280-420)/20160, places=4)
        self.assertAlmostEqual(v["record"]["width"], 100*560/20160, places=4)

    def test_20_core_and_summary(self):
        v = self.view(action="""
          record.core=[...document.querySelectorAll('#core strong')].map(e=>e.textContent);
          record.brief=q('#brief').innerText;
          tab('greedy');record.greedy=q('#brief').innerText;
          tab('manual');record.manual=q('#brief').innerText;
        """)["record"]
        self.assertEqual(v["core"], ["97.83%", "190.1 小時", "20,835 分鐘", "3,091.1 kg"])
        self.assertIn("提升 16.96 個百分點", v["brief"])
        self.assertIn("換側板次數增加 35 次", v["brief"])
        self.assertIn("提升 13.48 個百分點", v["greedy"])
        self.assertIn("未完成 1 張", v["manual"])

    def test_21_charts(self):
        r = self.view(action="""
          record.bars=[...document.querySelectorAll('#charts [data-series]')].map(e=>{
            const k=e.dataset.series, id=e.dataset.planId;
            const value=q('[data-field="'+k+'"][data-id="'+id+'"]').textContent;
            return [value,e.querySelector('output').textContent,parseFloat(e.querySelector('i').style.width)];
          });
        """)["record"]["bars"]
        self.assertEqual(len(r), 12)
        for value, shown, width in r:
            self.assertEqual(value, shown)
            self.assertTrue(0 <= width <= 100)
            if value.endswith("%"):
                self.assertAlmostEqual(width, float(value[:-1]), places=3)
        for start in (3, 6, 9):
            rows = r[start:start+3]
            numbers = [float(v.split()[0].replace(",", "")) for v, _, _ in rows]
            for num, (_, _, width) in zip(numbers, rows):
                self.assertAlmostEqual(width, num/max(numbers)*100, places=3)

    def test_22_invalid_chart(self):
        r = self.view("x.vns.kpi.準時率=NaN", """
          record.series=q('[data-series="準時率"][data-plan-id="vns"]').innerText;
          record.summary=q('#brief').textContent+q('#draft').textContent;
        """)["record"]
        self.assertIn("—", r["series"])
        self.assertIn("資料不足", r["summary"])
        self.assertNotRegex(r["summary"], "NaN|16.96|97.83")

    def test_23_filter(self):
        r = self.view(action="""
          const before=q('#kpis').textContent;
          input('#gFilter','late');record.late=count('#gantt .bar');
          input('#gFilter','A');record.a=count('#gantt .bar');
          input('#gMachine','C12');record.lanes=count('.lane');
          click('#gReset');record.all=count('#gantt .bar');
          record.same=q('#kpis').textContent===before;
          step('E02');input('#gFilter','moved');
          record.moved=new Set([...document.querySelectorAll('#gantt .bar')].map(e=>e.dataset.no)).size;
        """)["record"]
        self.assertTrue(0 < r["late"] < 576 and 0 < r["a"] < 576)
        self.assertEqual((r["lanes"], r["all"], r["same"], r["moved"]), (1, 576, True, 2))

    def test_24_selection_and_source(self):
        r = self.view(action="""
          record.start=q('#draftTitle').innerText;
          click('[data-adopt="vns"]');click('#confirmYes');tab('greedy');
          record.vns=q('th[data-column="vns"]').innerText;
          record.g=q('th[data-column="greedy"]').innerText;
          step('E01');record.event=q('#draft').innerText;
          record.nav=[...document.querySelectorAll('.nav a')].filter(a=>q(a.hash)).length;
        """)["record"]
        self.assertIn("系統計算摘要", r["start"])
        self.assertIn("已採用", r["vns"])
        self.assertNotIn("目前檢視", r["vns"])
        self.assertIn("目前檢視", r["g"])
        self.assertIn("預錄", r["event"])
        self.assertEqual(r["nav"], 8)


    def test_30_strategy_switch_and_table(self):
        r = self.view(action="""
          record.rows={};
          for(const b of document.querySelectorAll('[data-pref]')){
            b.click();
            record.rows[b.dataset.pref]=[q('#es-rec').dataset.choice,q('#es-view').value,
              [...document.querySelectorAll('[data-strategy="'+b.dataset.pref+'"] strong')].map(e=>e.textContent)];
          }
          record.groups=count('#es-chart g[data-group]');
          record.same=q('#es-same').textContent;
          record.adopt=q('#es-rec').textContent;
          click('[data-pref=cost_first]');record.cost=q('#es-rec').innerText;
          input('#es-base','cost_first');record.equal=q('#es-rec').innerText;
          for(let n=1;n<=10;n++) step('E'+String(n).padStart(2,'0'));
          record.last=q('#es-view').value;
        """)["record"]
        run = self.docs.parent / 'outputs/curing/strategies/static_42_360'
        saved = json.loads((run/'recommendations.json').read_text())['selected']
        self.assertEqual(set(r['rows']), set(saved))
        for key, (rec, view, values) in r['rows'].items():
            self.assertEqual((rec, view), (saved[key], key))
            self.assertEqual(len(values), 19)
        self.assertEqual(r['groups'], 4)
        self.assertIn('本次排程結果相同', r['same'])
        self.assertNotIn('已採用', r['adopt'])
        for text in ['減少', '下降', '個百分點', 'kg', '分鐘']:
            self.assertIn(text, r['cost'])
        self.assertIn('無差異', r['equal'])
        self.assertEqual(r['last'], 'cost_first')

    def test_31_strategy_invalid(self):
        r = self.view("""
          const row=M_FACTORY_DEMO.enterprise.strategies[0];
          Object.assign(row.kpis,{工單數:0,延遲總時數:Infinity,換線總分鐘:NaN,換模次數:null,換側板次數:'',違規數:0});
          delete row.kpis.未排產條數;
        ""","""
          record.text=q('#strategies').innerText;
          record.empty=count('[data-strategy=vip_first] strong[data-empty]');
        """)['record']
        self.assertGreaterEqual(r['empty'], 6)
        self.assertIn('目前無可用推薦結果', r['text'])
        self.assertNotRegex(r['text'], 'NaN|Infinity|undefined')


    def test_32_browser_source_geometry(self):
        data = self.view(action="""
          record.grid={};record.points={};record.span=innerWidth<=700?400:740;
          for(const c of document.querySelectorAll('[data-strategy]')){
            const key=c.parentElement.dataset.metric;
            (record.grid[c.dataset.strategy]??={})[key]=c.querySelector('strong').innerText;
          }
          for(const c of document.querySelectorAll('[data-dot]')){
            const m=c.parentElement.transform.baseVal.getItem(0).matrix;
            record.points[c.dataset.dot]=[m.e,m.f,c.r.baseVal.value];
          }
          record.front=q('#es-pareto').textContent;
          click('[data-pref=delivery_first]'); click('#es-follow');
          record.follow=[q('#es-view').value,q('[data-pref][aria-pressed=true]').dataset.pref];
          click('[data-es-pick=cost_first]');record.pick=q('#es-view').value;
        """)['record']
        self.assertEqual(data['follow'], ['balanced', 'delivery_first'])
        self.assertEqual(data['pick'], 'cost_first')
        run = self.docs.parent / 'outputs/curing/strategies/static_42_360'
        source = json.loads((run/'comparison.json').read_text())
        maximum = max(r['kpi']['首模報廢生胎重量kg_估計'] for r in source)
        for item in source:
            name = item['strategy']
            values = data['grid'][name]
            kpi = json.loads((run/name/'schedule_kpi.json').read_text())['KPI']
            for key, expected in kpi.items():
                text = values[key].replace(',', '')
                actual = float(text[:-1])/100 if text.endswith('%') else float(text.split()[0])
                self.assertAlmostEqual(actual, expected, msg=name+key)
            for key in ('modified_count', 'imminent_count'):
                self.assertEqual(values[key], str(item[key])+' 張')
            x, y, radius = data['points'][name]
            self.assertAlmostEqual(x, 46+data['span']*kpi['換線總分鐘']/25000, places=4)
            self.assertAlmostEqual(y, 256-200*(kpi['準時率']-.6)/.4, places=4)
            self.assertAlmostEqual((radius/11)**2, kpi['首模報廢生胎重量kg_估計']/maximum, places=5)
        for label in ['VIP 優先','交期優先','平衡策略','成本優先','穩定優先']:
            self.assertIn(label, data['front'])

    def test_33_dominance_and_missing_recommendations(self):
        r = self.view("""
          const model=M_FACTORY_DEMO.enterprise;
          delete model.recommendations;
          model.strategies[0].kpis.準時率=0;
        ""","""
          record.front=q('#es-pareto').textContent;
          record.none=q('#es-rec').textContent;
          record.zero=q('[data-metric=準時率] [data-strategy=vip_first] strong').textContent;
        """)['record']
        self.assertNotIn('VIP 優先', r['front'])
        self.assertIn('平衡策略', r['front'])
        self.assertEqual(r['zero'], '0.00%')
        self.assertIn('目前無可用推薦結果', r['none'])

    def test_34_mixed_experiment(self):
        r = self.view("M_FACTORY_DEMO.enterprise.strategies[0].dataset='other'",
                      "record.stop=q('#es-body').textContent;record.n=count('[data-dot]')")['record']
        self.assertIn('停止比較', r['stop'])
        self.assertEqual(r['n'], 0)


    def test_36_review_summary(self):
        r = self.view(action="""
          record.same=q('#es-rec').innerText;
          click('[data-pref=vip_first]');
          record.shared=q('#es-rec').innerText;
          record.neutral=count('#es-rec .es-good,#es-rec .es-bad');
          click('#es-other');record.other=q('#es-view').value;
          click('[data-pref=delivery_first]');record.title=q('#es-heading').textContent;
          record.rec=q('#es-rec').dataset.choice;
          record.cards=count('.es-stat');
          click('[data-pref=cost_first]');record.cost=q('#es-rec').innerText;
        """)['record']
        self.assertIn('與比較基準相同', r['same'])
        self.assertIn('相同的排程結果', r['shared'])
        self.assertEqual(r['neutral'], 0)
        self.assertNotIn(r['other'], ['vip_first', 'balanced'])
        self.assertEqual(r['rec'], 'balanced')
        self.assertEqual(r['title'], '檢視交期優先 · 比較基準為平衡策略')
        self.assertEqual(r['cards'], 4)
        self.assertIn('23.48 個百分點', r['cost'])
        self.assertIn(f'{(22545-10365)/22545:.2%}', r['cost'])

    def test_37_review_pixels(self):
        rows = self.view(action="""
          record.bars=[...document.querySelectorAll('#es-table tbody tr')].slice(0,7).map(tr=>
            [...tr.querySelectorAll('td[data-strategy]')].map(c=>[
              c.querySelector('strong').innerText,c.getBoundingClientRect().width,
              c.querySelector('i').getBoundingClientRect().width]));
        """)['record']['bars']
        self.assertEqual(len(rows), 7)
        for row in rows:
            self.assertEqual(len(row), 5)
            for label, width, pixels in row:
                self.assertGreater(pixels, 0)
                self.assertAlmostEqual(width, row[0][1], delta=1)
                for other, _, length in row:
                    if label == other:
                        self.assertAlmostEqual(pixels, length, delta=1)

    def test_38_review_frontier(self):
        r = self.view(action="""
          const line=q('#es-frontier');
          record.points=[...line.points].map(p=>[p.x,p.y]);
          record.groups=[...document.querySelectorAll('[data-group]')].map(g=>{
            const m=g.transform.baseVal.getItem(0).matrix;return [m.e,m.f]
          }).sort((a,b)=>a[0]-b[0]);
          click('#es-toggle');record.hidden=getComputedStyle(line).display;
          click('#es-toggle');record.visible=getComputedStyle(line).display;
        """)['record']
        self.assertEqual(len(r['points']), 4)
        self.assertEqual(r['points'], r['groups'])
        self.assertEqual(r['hidden'], 'none')
        self.assertNotEqual(r['visible'], 'none')

    def test_39_review_zero_reference(self):
        v = self.view("M_FACTORY_DEMO.enterprise.strategies.find(r=>r.id==='balanced').kpis.換線總分鐘=0",
                      "click('[data-pref=cost_first]');record.card=q('.es-stat').innerText")['record']['card']
        self.assertIn('10,365', v)
        self.assertNotRegex(v, 'Infinity|NaN|%')


    def test_42_strategy_workspace(self):
        r = self.view(action="""
          click('[data-pref=cost_first]');click('#es-gantt');
          record.initial=q('#ganttSub').innerText;
          input('#es-scenario','E03');
          record.event=q('#es-event').innerText;
          record.title=q('#ganttSub').innerText;
          record.draft=q('#draftTitle').innerText;
          input('#show','urgent');record.order=q('#orderTable').innerText;
          click('#es-home');record.home=q('#ganttSub').innerText;
        """)['record']
        self.assertIn('成本優先', r['initial'])
        self.assertIn('E03', r['title'])
        self.assertIn('規則', r['draft'])
        for key in ('event', 'order'):
            self.assertIn('WO2612R002', r[key])
        self.assertIn('VNS', r['home'])

    def test_43_strategy_decisions(self):
        r = self.view(action="""
          click('[data-pref=delivery_first]'); click('#es-adopt');
          record.warning=q('#es-facts').innerText;
          click('#es-cancel');record.cancel=q('#es-saved').disabled;
          click('#es-adopt');input('#es-reason','測試');click('#es-confirm');
          record.saved=q('#es-status').innerText;
          input('#es-scenario','E03');record.separate=q('#es-saved').disabled;
          input('#es-scenario','START');record.back=q('#es-status').innerText;
          click('#es-undo');record.undo=q('#es-saved').disabled;
        """)['record']
        self.assertIn('不同', r['warning'])
        self.assertTrue(r['cancel'] and r['undo'] and r['separate'])
        for key in ('saved','back'):
            self.assertIn('交期優先', r[key])

    def test_44_invalid_strategy(self):
        for mutation in ('r.kpis.違規數=1', 'delete M_FACTORY_DEMO.plans[r.plan]', 'r.fingerprint="bad"'):
            with self.subTest(mutation):
                self.assertTrue(self.view("const r=M_FACTORY_DEMO.enterprise.strategies.at(-1);"+mutation,
                    "record.lock=q('#es-adopt').disabled && q('#es-download').disabled")['record']['lock'])

    def test_45_event_table(self):
        grid = self.view(action="""
          input('#es-scenario','E03');record.grid={};
          for(const cell of document.querySelectorAll('[data-strategy]')){
            (record.grid[cell.dataset.strategy]??={})[cell.parentElement.dataset.metric]=cell.querySelector('strong').innerText;
          }
        """)['record']['grid']
        run = self.docs.parent/'outputs/curing/strategies/E03_45_120'
        self.assertEqual(len(grid), 5)
        for name, values in grid.items():
            kpi = json.loads((run/name/'schedule_kpi.json').read_text())['KPI']
            self.assertEqual(len(kpi), 17)
            for key, expected in kpi.items():
                text = values[key].replace(',', '')
                actual = float(text[:-1])/100 if text.endswith('%') else float(text.split()[0])
                self.assertAlmostEqual(actual, expected, msg=name+key)


    def test_46_storage_denied_and_filters(self):
        r = self.view("""
          Object.defineProperty(window,'localStorage',{get(){throw new Error('denied')}});
        ""","""
          input('#es-scenario','E03');click('[data-pref=vip_first]');
          click('#es-adopt');click('#es-confirm');
          record.saved=q('#es-status').textContent;
          input('#show','recent');record.recent=count('#orderTable tbody tr');
          input('#show','moved');record.moved=count('#orderTable tbody tr');
          input('#grade','A');input('#show','urgent');click('[data-pick]');
          click('#es-focus');record.bars=count('#gantt .bar.picked');
          input('#es-scenario','START');record.fresh=q('#es-saved').disabled;
        """)['record']
        self.assertIn('僅本次頁面有效', r['saved'])
        self.assertTrue(r['fresh'])
        preview = json.loads((self.docs.parent/'outputs/curing/strategies/E03_45_120/vip_first/preview.json').read_text())
        self.assertEqual(r['recent'], preview['imminent_count'])
        self.assertEqual(r['moved'], preview['modified_count'])
        self.assertGreater(r['bars'], 0)


if __name__ == "__main__":
    unittest.main()
