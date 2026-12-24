"""Regression tests for the decision website. No live inference is required."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import joint_trial
from src.ai.planning import Planner
from src.ui.decision_adapter import DecisionSession
from src.ui.decision_bridge import JointAgent
from src.ui.decision_facts import collect
from src.ui.decision_intent import parse_chinese
from src.ui.decision_requirements import detect
from src.ui.decision_response import compose, verify
from src.ui.decision_routes import route
from src.ui.decision_semantic_guard import Scope, record

FAULT = '12月15日下午3點C07故障停機3小時'
EACH = '成本優先和VIP優先分別有幾張延遲工單？'


class IncidentSafety(TestCase):
    def test_negatives_are_not_actions(self):
        for suffix in ('不要重排', '不重排', '請勿重排', '先不重新排程', '暫不試算',
                       '不需重排', '先不處理', '只看說明', '請勿執行重排'):
            with self.subTest(suffix=suffix):
                text = FAULT + '，' + suffix
                self.assertNotIn('event', parse_chinese(text, {}))
                self.assertIn(route(text, {})[0], ('negative', 'event_query'))

    def test_ambiguous_event_does_not_clear_confirmed_parent(self):
        agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()), iterations=0))
        agent.navigate('E03')
        list(agent.ask('請比較VIP優先'))
        agent.adopt('vip_first')
        before, ticket = agent.state(), agent.ticket
        for text in (FAULT + '，不重排', FAULT + '，請勿重排', FAULT + '，另外有急單插單',
                     FAULT + '，同時缺料', '12月15日晚上12點C07停機180分鐘',
                     '2027年' + FAULT, '2027/12/15 15:00 C07停機3小時',
                     FAULT + '（210分鐘）', FAULT + '，再停180分鐘'):
            with self.subTest(text=text), patch.object(Planner, 'get', side_effect=AssertionError):
                turn = list(agent.ask(text))
                self.assertFalse(turn[-1]['trace']['computed'])
                self.assertIn('未重排', turn[0]['text'])
                self.assertEqual(agent.state(), before)
                self.assertEqual(agent.ticket, ticket)
        self.assertTrue(agent.verified('vip_first'))

    def test_equivalent_durations_describe_one_outage(self):
        for suffix in ('', '（180分鐘）', '，也就是180分鐘', '(共180分鐘)', '（180分鐘），18:00恢復'):
            with self.subTest(suffix=suffix):
                kind, data = route(FAULT + suffix, {})
                self.assertEqual(kind, 'incident')
                event = data['event']
                self.assertEqual((event['duration_minutes'], event['until']), (180, '12/15 18:00'))

    def test_midnight_and_valid_year(self):
        for raw, expected in [('2026年12月15日凌晨12點','00:00'), ('12月15日中午12點','12:00')]:
            self.assertEqual(route(raw+'C07停機2小時', {})[1]['event']['start'], '12/15 '+expected)


class AnswerSafety(TestCase):
    def test_queries_use_the_saved_schedules(self):
        a = JointAgent(Planner(self.enterContext(TemporaryDirectory()), iterations=0))
        before = a.decision.context()
        cases = [
            (EACH, 'COMPLETE', ['成本優先的整體工單共230張,準時171張,延遲59張',
                                 'VIP優先的整體工單共230張,準時225張,延遲5張']),
            ('VIP優先與成本優先，換線分別幾小時？', 'COMPLETE', ['成本優先的換線時間為172.75小時', 'VIP優先的換線時間為375.75小時']),
            ('成本優先跟VIP優先換線各幾小時？', 'COMPLETE', ['成本優先的換線時間為172.75小時', 'VIP優先的換線時間為375.75小時']),
            ('成本優先和VIP優先的整體準時率各是多少？', 'COMPLETE', ['171/230','225/230']),
            ('成本優先的換線時間與人工相差幾小時？', 'COMPLETE', ['以人工班表為基準','14,895分鐘','248.25小時']),
            ('成本優先的換線比人工班表省幾小時？', 'COMPLETE', ['248.25小時','58.97%']),
            ('人工班表比成本優先多幾小時換線？', 'COMPLETE', ['以成本優先為基準','248.25小時','143.70%']),
            ('成本優先的換線次數比人工少幾次？', 'UNSUPPORTED', ['缺少換線次數']),
            ('成本優先換線幾小時？換線比人工少幾次？', 'PARTIAL', ['172.75小時','缺少換線次數']),
        ]
        for text, status, parts in cases:
            with self.subTest(text=text), patch.object(Planner, '_compute', side_effect=AssertionError):
                turn = list(a.ask(text))
                trace = turn[-1]['trace']
                body = ''.join(''.join([turn[0]['text'], *turn[0]['lines']]).split()).replace('，', ',')
                for part in parts:
                    self.assertIn(part, body)
                if status == 'UNSUPPORTED':
                    self.assertNotIn('分鐘', body)
                self.assertEqual(trace['quality']['completeness']['completeness_status'], status)
                self.assertEqual(a.decision.context(), before)
                self.assertFalse(trace['calls'])

    def test_missing_clause_cannot_self_certify(self):
        # Simulate a parser dropping a subject before both rendering and verification.
        keys = ['cost_first', 'vip_first', 'balanced', 'delivery_first', 'stability_first', 'manual']
        rows = {key:record(i+1,10,1,2,60,5,key,'fixture') for i,key in enumerate(keys)}
        ev = Scope('START', rows, 'cost_first', None)
        kind, _ = route(EACH, DecisionSession().context())
        req = detect(EACH, 'START', kind, {}, None)
        req['clauses'] = req['clauses'][:1]
        req['subjects'] = req['subjects'][:1]
        lines, proof = compose(req, collect(req, ev, 'test'), [], None)
        check = verify(req, lines, proof, dict(text=lines[0],lines=lines[1:]))
        self.assertFalse(check['visible_match'])
        self.assertNotEqual(check['completeness_status'], 'COMPLETE')


class LocalEndpoint(TestCase):
    def test_port_is_opt_in_and_loopback_only(self):
        flags = ['--ollama', '--authorized-qwen']
        with patch.dict('os.environ', {'MFACTORY_QWEN':'authorized'}):
            for port in (11434, 21434):
                args = flags if port == 11434 else flags + ['--ollama-port', str(port)]
                with self.subTest(port=port), patch('sys.argv', ['joint_trial.py', *args]), \
                        patch.object(joint_trial, 'LocalOllama', side_effect=RuntimeError('stop')) as create:
                    with self.assertRaisesRegex(RuntimeError, 'stop'):
                        joint_trial.main()
                    create.assert_called_once_with(port)

    def test_invalid_or_unauthorized_never_starts(self):
        with patch.object(joint_trial,'LocalOllama') as client, \
                patch.object(joint_trial.server,'ThreadingHTTPServer') as server, redirect_stderr(StringIO()):
            for enabled, flags in [(False,['--ollama','--authorized-qwen']), (True,['--ollama']),
                                   (True,['--authorized-qwen']), (True,['--ollama-port','21434'])] + [
                    (True,['--ollama','--authorized-qwen','--ollama-port',p])
                    for p in ('0','65536','8350','http://example.org')]:
                with self.subTest(flags=flags), patch('sys.argv',['joint_trial.py',*flags]), \
                        patch.dict('os.environ', {'MFACTORY_QWEN':'authorized' if enabled else ''}):
                    with self.assertRaises(SystemExit):
                        joint_trial.main()
            client.assert_not_called()
            server.assert_not_called()

    def test_transport_rejects_redirect_wrong_model_and_unfinished_message(self):
        import json
        from src.ai.llm import ModelError
        from unittest.mock import Mock
        api = joint_trial.LocalOllama(21434)
        packet = {'done':True, 'model':api.model, 'message':{'content':'{"ok":true}'}}
        with patch('joint_trial.HTTPConnection') as connect:
            for status, body in [(302,packet),(200,dict(packet,model='other')),
                                 (200,dict(packet,done=False)),(200,{'error':'no model'})]:
                with self.subTest(status=status,model=body.get('model')):
                    response = Mock(status=status)
                    response.read.return_value = json.dumps(body).encode()
                    connect.return_value.getresponse.return_value = response
                    with self.assertRaises(ModelError):
                        api.chat_json('system', 'prompt', {})
            self.assertEqual(connect.call_count,4)
            for call in connect.call_args_list:
                self.assertEqual(call.args[:2],('127.0.0.1',21434))

    def test_offline_startup_never_contacts_ollama(self):
        with patch('sys.argv',['joint_trial.py']), patch.dict('os.environ',{'MFACTORY_QWEN':'authorized'}), \
                patch.object(joint_trial.server,'ThreadingHTTPServer') as server, \
                patch('http.client.HTTPConnection.connect',side_effect=AssertionError), redirect_stdout(StringIO()):
            joint_trial.main()
            make=server.call_args.args[1].keywords['app']
            self.assertFalse(make.model['ready'])


class SafetyExamples(TestCase):
    def test_conditional_risk_example(self):
        from tests.test_ai_agent import FakeModel, tool
        model = FakeModel(tool('answer_question'), {'answer':'若等候合批，急單可能較晚開工。'})
        agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0), model)
        turn = list(agent.ask('成本優先對急單有何風險？'))
        self.assertIn('不要把假設接成確定結果', model.calls[1][1])
        self.assertTrue(turn[-1]['trace']['quality']['first_answer_valid'])

    def test_no_planning_outside_horizon(self):
        for text in ('12月14日凌晨1點C07停機2小時','12月28日06:30 C07停機1小時'):
            with self.subTest(text=text):
                self.assertEqual(route(text, {})[0], 'clarify_event')

    def test_unverified_numeric_line_cannot_self_certify(self):
        keys = ['cost_first', 'vip_first', 'balanced', 'delivery_first', 'stability_first', 'manual']
        rows = {key:record(i+1,10,1,2,60,5,key,'fixture') for i,key in enumerate(keys)}
        ev = Scope('START', rows, 'cost_first', None)
        req = detect(EACH, 'START', 'kpi', {}, None)
        lines, proof = compose(req, collect(req, ev, 'test'), [], None)
        self.assertIn('延遲 9 張', lines[0])
        self.assertIn('延遲 8 張', lines[1])
        # Inject the very same owner mix-up in both the renderer and its self-check.
        swapped = [lines[0].replace('延遲 9 張','延遲 8 張'), lines[1].replace('延遲 8 張','延遲 9 張')]
        forged = dict(zip(proof, swapped))
        with patch('src.ui.decision_response._assemble', return_value=(swapped, forged)):
            result = verify(req,swapped,forged,dict(text=swapped[0],lines=swapped[1:]))
        self.assertFalse(result['visible_match'])

    def test_same_tab_keeps_ticket(self):
        agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0))
        list(agent.ask('請比較VIP優先'))
        agent.adopt('vip_first')
        before = agent.state()
        self.assertEqual(agent.navigate('START'), before)
        self.assertTrue(agent.verified('vip_first'))

    def test_two_local_ollama_stubs(self):
        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from src.ui.decision_bridge import Client

        class Probe(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.calls.append((self.path, request))
                self.send_response(200)
                self.end_headers()
                body = dict(done=True, model=request['model'], message={'content':'{"ok":true}'})
                self.wfile.write(json.dumps(body).encode())

        def endpoint():
            server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Probe))
            server.calls = []
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 3)
            self.addCleanup(server.shutdown)
            return server

        left, right = endpoint(), endpoint()
        with patch.dict('os.environ', {'AI_OLLAMA_URL':f'http://127.0.0.1:{left.server_port}'}):
            self.assertTrue(Client(joint_trial.LocalOllama(right.server_port)).available())
        self.assertFalse(left.calls)
        self.assertEqual(len(right.calls), 1)
        path, body = right.calls[0]
        self.assertEqual(path, '/api/chat')
        self.assertEqual(body['model'], 'qwen3.5:9b-q4_K_M')
        self.assertEqual(body['options'], dict(num_ctx=8192, seed=42, temperature=0))
        self.assertFalse(body['stream'])
        self.assertFalse(body['think'])


class OrderStatus(TestCase):
    def test_manual_unfinished_is_not_late(self):
        agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0))
        for word in ('延遲','未準時','未排完'):
            with self.subTest(word=word):
                turn = list(agent.ask(f'人工班表有幾張{word}工單？'))
                body = turn[0].get('text', '')
                for expected in ('準時 186 張', '未準時 44 張', '延遲 43 張', '未排完 1 張'):
                    self.assertIn(expected, body)
                self.assertNotIn('延遲 44 張',body)
                self.assertTrue(turn[-1]['trace']['quality']['final_answer_complete'])
                self.assertFalse(turn[-1]['trace']['calls'])
        turn = list(agent.ask('人工班表A級未排完工單有幾張？'))
        self.assertIn('未排完 0 張', turn[0]['text'])
        self.assertIn('延遲 7 張', turn[0]['text'])

    def test_model_must_distinguish_statuses(self):
        from src.ui.decision_semantic_guard import scope, semantic, plans_for
        pool=scope('START', 'manual')
        self.assertEqual(plans_for(pool,['manual'])['人工班表']['未準時工單'],44)
        for text in ('人工班表延遲工單43張。','人工班表未準時工單44張。','人工班表未排完工單1張。'):
            self.assertFalse(semantic(text,pool)[0],text)
        for text in ('人工班表延遲工單44張。','人工班表未準時工單43張。','人工班表未排完工單0張。'):
            self.assertTrue(semantic(text,pool)[0],text)
