"""One opt-in Codex response per verified PTT submission, no transcript persistence."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time

from .radio_tx import transmit, prepare_turn
from .reply_gain import prepare_pcm, soften_pauses
from .reply_queue import replies, render


def digest(text):
    return hashlib.sha256(text.strip().encode()).hexdigest()


def follow(rows, expected):
    turn = final = None
    matched = False
    for row in rows:
        p = row['payload']
        kind = p.get('type')
        if row['type'] == 'event_msg':
            if kind == 'task_started':
                if turn or not p.get('turn_id'):
                    return
                turn = p['turn_id']
            elif kind == 'turn_aborted':
                return
            elif kind == 'task_complete':
                if matched and final and turn == p.get('turn_id') and p.get('last_agent_message') == final:
                    return final
                return
        elif row['type'] == 'response_item' and kind == 'message':
            if p['role'] == 'user':
                if not turn:
                    print('回传跳过 · 未见新一轮开始，请等绑定聊天空闲后再提问', flush=True)
                    return
                if matched or len(p['content']) != 1:
                    return
                item = p['content'][0]
                if item['type'] != 'input_text' or digest(item['text']) != expected:
                    return
                matched = True
            elif p['role'] == 'assistant' and p.get('phase') == 'final_answer':
                if not matched or final or len(p['content']) != 1:
                    return
                item = p['content'][0]
                if item['type'] != 'output_text':
                    return
                final = item['text']


def tail(path, mark, valid):
    with path.open('rb') as f:
        f.seek(mark)
        warn_at = time.monotonic()+8
        while valid():
            if f.tell() == mark and time.monotonic() >= warn_at:
                print('回传等待 · 绑定聊天没有新增记录，请核对当前聊天与双向语音设置', flush=True)
                warn_at = float('inf')
            pos = f.tell()
            line = f.readline(2**22)
            if len(line) == 2**22:
                raise ValueError('oversized event')
            if not line.endswith(b'\n'):
                f.seek(pos)
                time.sleep(.25)
                continue
            yield json.loads(line)


def rollout(thread):
    home = Path.home()/'.codex'
    with sqlite3.connect((home/'state_5.sqlite').as_uri()+'?mode=ro', uri=True, timeout=.1) as db:
        path, = db.execute('select rollout_path from threads where id=? and archived=0',
                           (thread,)).fetchone()
    path = Path(path).resolve()
    if not path.is_relative_to((home/'sessions').resolve()) or not path.name.endswith(thread+'.jsonl'):
        raise ValueError('unverified chat')
    return path


class Bridge:
    def __init__(self, rt, stop, monitor, plan):
        self.rt, self.stop, self.monitor = rt, stop, monitor
        self.plan = plan
        self.group = plan['groups']['codex']
        self.chat = plan['chat']
        self.pending = self.ready = self.worker = None
        self.generation = 0
        self.until = 0
        # A single microphone must never have overlapping local checks.
        self.probes = ThreadPoolExecutor(max_workers=1, thread_name_prefix='commvm-probe')

    def cancel(self):
        self.generation += 1
        if self.pending:
            self.pending[-1].cancel()
        self.pending = self.ready = None

    def begin(self, group, press):
        self.cancel()
        if group != self.group or not press or press[0] != group:
            return
        try:
            path = rollout(self.chat)
            mark = path.stat().st_size
            epoch, sid = self.generation, press[1]
            if (self.rt/'reply-once').exists() and (self.rt/'reply-once.used').exists():
                print('单次回传已用完 · 不再发射', flush=True)
                return
            started = time.monotonic()
            self.deadline = float('inf')
            def valid():
                return time.monotonic() < self.deadline and self.valid(epoch, sid)
            def check():
                if not valid():
                    raise RuntimeError('cancelled')
                result = prepare_turn(self.rt, self.group, valid)
                print(f'回传自检通过 · 按键后 {time.monotonic()-started:.2f} 秒', flush=True)
                return result
            self.pending = path, mark, epoch, valid, self.probes.submit(check)
        except Exception:
            print('回传跳过 · 无法定位指定聊天', flush=True)

    def valid(self, epoch, sid):
        return (not self.stop.is_set() and epoch == self.generation
                and self.monitor.reply_current(self.group, sid))

    def submitted(self, fingerprint):
        ticket, self.pending = self.pending, None
        if not ticket or not re.fullmatch('[a-f0-9]{64}',fingerprint):
            return
        if self.worker and self.worker.is_alive():
            return
        path, mark, epoch, valid, probe = ticket
        print('回传等待 · 绑定聊天尾号 '+self.chat[-6:], flush=True)
        submitted = time.monotonic()
        self.deadline = submitted + 180
        def wait():
            try:
                answer = follow(tail(path,mark,valid),fingerprint)
                if not answer or not valid():
                    print('回传跳过 · 对话未匹配或已取消', flush=True)
                    return
                event = dict(agent='codex',turn_id=str(epoch),role='assistant',
                             phase='final_answer',text=answer)
                text, = replies([json.dumps(event)])
                if len(text)>self.plan['limit']:
                    raise ValueError('too long')
                raw = render(text,self.plan['voice'],self.plan['rate'])
                if self.plan.get('soften') is True:
                    raw = soften_pauses(raw)
                pcm = prepare_pcm(raw)
                rendered = time.monotonic()
                prepared = probe.result(timeout=15)
                if valid():
                    now = time.monotonic()
                    print(f'回传准备完成 · 提交到合成 {rendered-submitted:.2f} 秒 · 额外等待自检 {now-rendered:.2f} 秒', flush=True)
                    self.ready = valid, pcm, prepared
            except Exception as exc:
                print('回传已跳过 · '+type(exc).__name__,flush=True)
        self.worker = threading.Thread(target=wait,daemon=True)
        self.worker.start()

    def busy(self, group):
        if self.worker and self.worker.is_alive() and self.ready is None and time.monotonic()<self.until:
            return True
        if self.ready:
            valid, pcm, prepared = self.ready
            self.ready = None
            if group != self.group or not valid():
                return False
            def send():
                try:
                    # A local acceptance run may cap the session at one attempt,
                    # including across scrcpy reconnects and worker restarts.
                    if (self.rt/'reply-once').exists():
                        try:
                            (self.rt/'reply-once.used').touch(exist_ok=False)
                        except FileExistsError:
                            print('单次回传已用完 · 不再发射', flush=True)
                            return
                    transmit(self.rt,group,pcm,valid,prepared=prepared)
                except Exception as exc:
                    print('回传中止 · 不重发 · '+type(exc).__name__,flush=True)
                finally:
                    self.until = time.monotonic()+.8
            self.until = float('inf')
            self.worker = threading.Thread(target=send,daemon=True)
            self.worker.start()
            return True
        return time.monotonic()<self.until

    def close(self):
        self.cancel()
        self.probes.shutdown(wait=False, cancel_futures=True)
        if self.worker and self.until == float('inf'):
            self.worker.join(timeout=6)


def load_bridge(rt, stop, monitor, fingerprint):
    try:
        data = (rt/'reply-plan.json').read_bytes()
        if hashlib.sha256(data).hexdigest() != fingerprint:
            raise ValueError('binding changed')
        p = json.loads(data)
        if (p.get('live') is True and p['enabled'] is True and
                re.fullmatch('[a-f0-9-]{36}',p['chat']) and p['groups']['codex'].strip()
                and p['voice'] in ('Tingting','Eddy (中文（中国大陆）)')
                and 120 <= p['rate'] <= 240 and 20 <= p['limit'] <= 180):
            return Bridge(rt,stop,monitor,p)
    except Exception:
        pass
    print('回传未启用 · 请检查聊天和群绑定',flush=True)
