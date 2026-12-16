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

    def test_single_vm_audio_guard(self):
        from radio_tx import isolated_music
        data = (b'- STREAM_MUSIC:\n   Muted: false\n   Current: 2 (speaker): 0, 40000000 (default): 5\n'
                b'   Devices: remote_submix(8000)\n- STREAM_ALARM:\n   Muted: true\n')
        self.assertTrue(isolated_music(data))
        for unsafe in (data.replace(b': 0,', b': 1,'), data.replace(b'8000)', b'8000), speaker(2)'),
                       data.replace(b'remote_submix(8000)', b'speaker(2)'), b''):
            self.assertFalse(isolated_music(unsafe))

    def test_stream_single_reader(self):
        from concurrent.futures import ThreadPoolExecutor
        from radio_tx import stream_packets
        import threading
        from unittest.mock import Mock
        owner = threading.get_ident()
        packets, polls = [], []
        def valid():
            polls.append(threading.get_ident())
            return True
        with ThreadPoolExecutor(1) as pool:
            inject = Mock()
            inject.future.side_effect = lambda it,timeout: pool.submit(packets.extend,it)
            stream_packets(inject, bytes(640), bytes, valid)
        self.assertEqual(packets,[bytes(320)]*2)
        self.assertEqual(set(polls),{owner})
