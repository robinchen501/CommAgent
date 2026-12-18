import unittest
from routed_reply import Router


class TestRouter(unittest.TestCase):
    def setUp(self):
        self.r = Router([['Codex','A'], ['Muse','B']])
        self.r.observe(' codex ')
        self.start = dict(kind='start', agent='A', turn_id='1', group='Codex')
        self.r.accept(self.start)
        self.final = dict(kind='reply', agent='a', turn_id='1', role='assistant',
                          phase='final_answer', text='完成')

    def test_once(self):
        for patch in [dict(role='user'), dict(agent='B'), dict(phase='commentary'), dict(turn_id='2')]:
            self.assertIsNone(self.r.accept(dict(self.final, **patch)))
        token, _ = self.r.accept(self.final)
        self.assertTrue(self.r.current(token))
        self.r.accept(self.start)
        self.assertIsNone(self.r.accept(self.final))
        self.r.observe('Muse')
        self.r.observe('Codex')
        self.assertFalse(self.r.current(token))

    def test_late(self):
        self.r.observe('Muse')
        self.r.observe('Codex')
        self.r.accept(self.start)
        self.assertIsNone(self.r.accept(self.final))

    def test_unknown(self):
        for group in (None, 'Other', 'Muse'):
            self.r.observe(group)
            self.r.accept(dict(self.start, turn_id=str(self.r.epoch)))
            self.assertFalse(self.r.pending)

    def test_conflict(self):
        for pair in [['codex','B'], ['Muse','a']]:
            with self.assertRaises(ValueError):
                Router([['Codex','A'], pair])

class PlanTest(unittest.TestCase):
    def test_settings(self):
        from routed_reply import configuration
        plan = dict(enabled=True, voice='Tingting', rate=180, limit=100, groups={'A':'群一'})
        router, options = configuration(plan)
        self.assertEqual(router.routes, {'群一':'a'})
        self.assertEqual(options['limit'], 100)
        for change in [dict(enabled=False), dict(rate=250), dict(limit=1), dict(voice='unknown'),
                       dict(groups={}), dict(groups={'a':'群一','b':'群一 '})]:
            with self.assertRaises(ValueError):
                configuration(dict(plan, **change))
