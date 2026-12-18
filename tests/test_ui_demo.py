import unittest
from src.ui.workflow import build, recovery


class RecoveryTests(unittest.TestCase):
    def test_real_cases(self):
        rows = {m['id']: m for m in build()['messages']}
        for mid, label, formula in [('MSG003', '已修正', '09:40 + 12 小時 = 21:40'),
                                    ('MSG013', '已補算', '02:30 + 16 小時 = 18:30')]:
            self.assertEqual(rows[mid]['validation'], label)
            self.assertIn(formula, rows[mid]['correction'])
        self.assertNotIn('修正', rows['MSG013']['correction'])
        self.assertFalse(rows['MSG001']['event'])

    def test_equal_and_overnight(self):
        end = '2026-12-16 02:00'
        for raw, label in [(None, '已補算'), (end, '已通過'), ('2026-12-16 01:59', '已修正')]:
            status, detail = recovery('2026-12-15 22:00', 4, raw, end)
            self.assertEqual(status, label)
            self.assertIn('12/16 02:00', detail)

    def test_invalid_or_missing(self):
        start, end = '2026-12-15 09:40', '2026-12-15 21:40'
        self.assertEqual(recovery(start, None, end, end)[0], '已通過')
        self.assertEqual(recovery(start, None, None, None)[0], '缺少資料')
        for args in [('bad', 12, None, end), (start, 12, '25:01', end),
                     (start, 12, None, start), (start, 0, None, end), (start, None, start, start)]:
            self.assertEqual(recovery(*args)[0], '驗證失敗')


class PresentationTests(unittest.TestCase):
    """Drive both documents over loopback so localStorage has a real origin."""
    def test_tour(self):
        self.run_tour(False)

    def test_saved_plan_after_limit_changes(self):
        self.run_tour(True)

    def run_tour(self, boundary):
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        from pathlib import Path
        import shutil
        import subprocess
        import tempfile
        import threading

        chrome = (shutil.which('google-chrome') or shutil.which('chromium') or
                  shutil.which('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
        if not chrome:
            self.skipTest('Chrome unavailable')
        docs = Path(__file__).resolve().parents[1] / 'docs'
        probe = """
        <script>
        (async()=>{
          const q=s=>document.querySelector(s), frame=()=>q('#tour iframe').contentDocument;
          const b=s=>frame().querySelector(s), stage=()=>Number(b('body')?.dataset.stage);
          const wait=async f=>{for(let j=0;j<150;j++){if(f())return;await new Promise(r=>setTimeout(r,30));}
                               throw Error('timeout '+f)};
          const check=(v,label)=>{if(!v)throw Error(label)};
          const key=(k,t=document.body)=>t.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}));
          const step=n=>{q('#jump').value=n;q('#jump').dispatchEvent(new Event('change'))};
          const click=s=>q(s).click();
          click('[data-adopt=vns]');click('#confirmYes');
          q('#bc-overall').value='96.12';
          const original=JSON.stringify(localStorage);
          click('main [data-tour]');await wait(()=>stage()===1);
          key('ArrowLeft');check(stage()===1,'start');
          for(let n=2;n<=10;n++){
            key('ArrowRight');check(stage()===n,'step '+n);
            const text=b('body').innerText;
            if(n===5)check(text.includes('E01'),'rush');
            if(n===6)check(text.includes('207.8'),'loss');
            if(n===7)check(text.includes('21:40') && text.includes('已修正'),'time');
            if(n===9){
              check(text.includes('0 / 5') && b('#es-adopt').disabled,'blocked');
              key('ArrowRight',b('#bc-overall'));check(stage()===9,'input');
            }
          }
          key('ArrowRight');check(stage()===10 && b('#es-adopt').disabled,'end');
          b('#relax').click();
          check(b('#bc-result').textContent.includes('1 / 5') && b('#es-view').value==='vip_first','vip');
          b('#es-adopt').click();key('Home');check(stage()===10,'modal');
          b('#es-confirm').click();
          check(!b('#es-saved').disabled && original===JSON.stringify(localStorage),'storage');
          if (BOUNDARY) {
            step(9);
            for (const value of ['', '101', '95']) {
              const field=b('#bc-overall');
              field.value=value;
              field.dispatchEvent(new Event('input',{bubbles:true}));
              check(b('#es-saved').disabled,'stale download '+value);
              check(b('#es-adopt').disabled && !b('#bc-result [data-winner]'),'blocked '+value);
              check(b('#es-status').textContent.includes(value==='95'?'不符合':'無效'),'status '+value);
            }
            step(10);
            check(b('#es-saved').disabled && b('#es-adopt').disabled,'revisit');
            b('#relax').click();
            check(!b('#es-saved').disabled,'revalidated');
          }
          step(8);check(stage()===8,'jump');
          click('#restart');await wait(()=>stage()===1);key('End');
          check(b('#es-saved').disabled,'restart');
          key('Escape');await wait(()=>!q('#tour').open);
          check(q('#bc-overall').value==='96.12' && original===JSON.stringify(localStorage),'restore');
          history.forward();await wait(()=>stage()===1);
          history.back();await wait(()=>!q('#tour').open);
          check(original===JSON.stringify(localStorage),'back');
          document.body.textContent='tour-passed';
        })().catch(e=>document.body.textContent='tour-failed '+e);
        </script>"""
        probe = probe.replace('BOUNDARY', 'true' if boundary else 'false')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'site'
            root.mkdir()
            for name in ('index.html', 'demo-data.js', 'workflow-data.js', 'workflow.js',
                         'demo.js', 'demo.css', 'favicon.svg'):
                shutil.copyfile(docs/name, root/name)
            page = root/'index.html'
            html = page.read_text(encoding='utf-8')
            page.write_text(html.replace('</body>', probe.replace('(async()=>', 'if (parent===window) (async()=>')
                                         + '</body>'), encoding='utf-8')

            class Handler(SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=str(root), **kwargs)

                def log_message(self, *args):
                    pass

            with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    result = subprocess.run([chrome, '--headless', '--no-first-run', '--disable-background-networking',
                                             '--virtual-time-budget=18000', '--dump-dom', f'--user-data-dir={tmp}/profile',
                                             f'http://127.0.0.1:{server.server_port}/'],
                                            capture_output=True, text=True, timeout=60, check=True)
                finally:
                    server.shutdown()
            self.assertIn('>tour-passed</body>', result.stdout[-300:])
