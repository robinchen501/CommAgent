import json
import unittest
from reply_queue import replies


def event(text='测试', **kwargs):
    obj = dict(role='assistant', phase='final_answer', turn_id='1', agent='A', text=text)
    obj.update(kwargs)
    return json.dumps(obj)


class QueueTest(unittest.TestCase):
    def test_order(self):
        lines = [event(role='user'), event(phase='commentary'), event(), event(),
                 event('第二条', agent='B'), event('第三条', turn_id='2')]
        self.assertEqual(list(replies(lines)), ['测试', '第二条', '第三条'])

    def test_markup(self):
        lines = [event('```py\nprint(1)\n```'), event('**完成** [报告](https://example.org) `abc`')]
        self.assertEqual(list(replies(lines)), ['完成 报告'])

    def test_limits(self):
        for lines in ([event('[[rate 200]]')], [event(turn_id='')], [event('字'*181)],
                      [event(turn_id=str(i)) for i in range(17)]):
            with self.assertRaises(ValueError):
                list(replies(lines))
