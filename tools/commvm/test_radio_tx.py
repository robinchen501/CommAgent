import unittest
from radio_tx import button, hold


class RadioTests(unittest.TestCase):
    def test_ready(self):
        edges = []
        states = iter([False, False, True])
        hold(edges.append, lambda:next(states), lambda:edges.append('audio'), lambda:True)
        self.assertEqual(edges, [200,'audio',0])

    def test_timeout_and_cancel(self):
        edges = []
        with self.assertRaises(RuntimeError):
            hold(edges.append,lambda:False,self.fail,lambda:True,timeout=0)
        self.assertEqual(edges, [200,0])
        with self.assertRaises(RuntimeError):
            hold(self.fail,lambda:True,self.fail,lambda:True)

    def test_release_on_error(self):
        edges = []
        with self.assertRaises(ZeroDivisionError):
            hold(edges.append,lambda:bool(edges),lambda:1/0,lambda:True)
        self.assertEqual(edges,[200,0])

    def test_group(self):
        xml = b'<hierarchy><node resource-id="com.ifengyu.intercom:id/title" text="A"/><node resource-id="com.ifengyu.intercom:id/ll_hold_on_to_speak" enabled="true" bounds="[10,20][50,60]"/></hierarchy>'
        self.assertEqual(button(xml,'A'),(30,40))
        with self.assertRaises(ValueError):
            button(xml,'B')
