"""Compare two fixed time mappings on a paired 8 kHz AudioFlinger dump and AMR."""
import re
from pathlib import Path
import sys
import numpy as np
from audit import samples


def snapshot(text):
    if 'Sample rate: 8000 Hz' not in text or '1 Tracks of which 1 are active' not in text:
        raise ValueError('need one active 8k track')
    frames = int(re.search(r'Frames read: (\d+)', text)[1])
    fields = text.split('FrmCnt FrmRdy Sil',1)[1].splitlines()[1].split()
    if fields[0]!='yes' or fields[9]!='8000' or fields[13:15]!=['0','n']:
        raise ValueError('unexpected track state')
    rows = text.split('resolution: 50.0 ms):',1)[1].split('\n\n',1)[0]
    power = []
    for line in rows.strip().splitlines():
        stamp, values = line.strip().split(': ',1)
        h,m,s = map(float,stamp.split()[-1].split(':'))
        t = h*3600+m*60+s
        if not power:
            start = t
        if abs(t-start-.05*len(power))>.002:
            raise ValueError('power history gap')
        power.extend(map(float,values.strip(' []').split()))
    return fields[1:5], frames, int(fields[11],16), start, np.array(power)


def paired(a,b):
    if a[0]!=b[0] or a[3]!=b[3] or not np.array_equal(a[4],b[4][:len(a[4])]):
        raise ValueError('not a shared session prefix')
    return b[1]-a[1], b[2]-a[2], b[4]


def fit(db, pcm, width):
    if len(db)!=36 or width not in (400,500):
        raise ValueError('expected 36 bins and fixed time mapping')
    y = pcm.astype(float)/32768
    c = np.r_[0,np.cumsum(y*y)]
    idx = np.arange(0,12001,8)[:,None]+np.arange(37)*width
    if idx.max()>len(y):
        raise ValueError('short capture')
    levels = 10*np.log10(np.maximum(1e-12,np.diff(c[idx])/width))
    def corr(sl):
        a = db[sl].clip(-40)
        b = levels[:,sl].clip(-40)
        if a.std()<1:
            raise ValueError('insufficient variation')
        return ((b-b.mean(1)[:,None])*(a-a.mean())).mean(1)/(b.std(1)*a.std()+1e-12)
    train = corr(slice(18))
    k = int(train.argmax())
    return k, float(train[k]), float(corr(slice(18,None))[k])


if __name__ == '__main__':
    lib, early, late, *clips = map(Path,sys.argv[1:])
    read, server, db = paired(snapshot(early.read_text()),snapshot(late.read_text()))
    print('read and server deltas',read,server)
    for i, path in enumerate(clips):
        pcm = samples(path,lib)
        for width in (400,500):
            print(i,width,'offset_ms=%d train=%.3f held=%.3f' % fit(db,pcm,width))
