"""Offline route replay. Only trusted channel observations may advance the epoch."""
import argparse
import json
from pathlib import Path
import sys
if __package__:
    from .reply_queue import ALL_VOICES, replies, run
else:
    from reply_queue import ALL_VOICES, replies, run


def name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('missing route identity')
    return value.strip().lower()


class Router:
    def __init__(self, pairs):
        self.routes = {}
        for group, agent in pairs:
            g, a = name(group), name(agent)
            if g in self.routes or a in self.routes.values():
                raise ValueError('ambiguous binding')
            self.routes[g] = a
        self.epoch = 0
        self.group = None
        self.pending = {}
        self.used = set()

    def observe(self, group):
        self.epoch += 1
        self.pending.clear()
        self.group = None
        if group is not None:
            self.group = name(group)

    def accept(self, event):
        kind = event['kind']
        if kind == 'channel':
            self.observe(event['group'])
            return
        if kind not in ('start', 'reply'):
            raise ValueError('unknown event')
        agent = name(event['agent'])
        turn = event['turn_id']
        if not isinstance(turn, str) or not turn.strip():
            raise ValueError('missing turn')
        key = (agent, turn)
        if kind == 'start':
            if key in self.used:
                return
            self.used.add(key)
            if self.routes.get(self.group) == agent and name(event['group']) == self.group:
                self.pending[key] = (self.group, self.epoch)
            return
        if key not in self.pending or not list(replies([json.dumps(event)])):
            return
        return self.pending.pop(key), event

    def current(self, token):
        return self.group in self.routes and token == (self.group, self.epoch)


def configuration(value):
    if isinstance(value, list):
        return Router(value), {}
    if value.get('enabled') is not True:
        raise ValueError('offline replies disabled')
    voice, rate, limit = (value[k] for k in ('voice','rate','limit'))
    if voice not in ALL_VOICES or type(rate) != int or not 120 <= rate <= 240:
        raise ValueError('invalid voice settings')
    if type(limit) != int or not 20 <= limit <= 1000 or not value['groups']:
        raise ValueError('invalid reply limit or missing groups')
    return Router((g,a) for a,g in value['groups'].items()), dict(voice=voice,rate=rate,limit=limit)


def replay(router, events, feed, output, **settings):
    # Prevalidate all events. Never mix distinct turns in a single PCM file.
    jobs = []
    for event in events:
        job = router.accept(event)
        if job:
            if len(next(replies([json.dumps(job[1])]))) > settings.get('limit', 180):
                raise ValueError('configured length exceeded')
            jobs.append(job)
        if len(jobs) > 16:
            raise ValueError('batch limit')
    if not jobs:
        raise ValueError('no eligible replies')
    output.mkdir(mode=0o700)
    manifest = []
    for i, ((group, epoch), event) in enumerate(jobs):
        filename = f'{i:02}.pcm'
        with (output/filename).open('xb') as sink:
            run([json.dumps(event)], feed, sink, **settings)
        manifest.append(dict(file=filename, group=group, epoch=epoch, agent=name(event['agent'])))
    # Historical replay only. The manifest is never a live send authorization.
    (output/'routes.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('feed', type=Path)
    p.add_argument('bindings', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--original', action='store_true', help='use original gain instead of -3 dB')
    args = p.parse_args()
    raw = sys.stdin.buffer.read(262145)
    if len(raw) > 262144:
        p.error('batch too large')
    router, settings = configuration(json.loads(args.bindings.read_text()))
    replay(router,
           map(json.loads, raw.decode().splitlines()), args.feed.resolve(), args.output, original=args.original, **settings)
