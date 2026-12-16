"""Compare quiet periodic energy with speech alignment, without saving any audio."""
import numpy as np


def compare(x, y):
    x, y = x.astype(float), y.astype(float)
    if len(y)<320*60 or len(x)<320:
        raise ValueError('short fixture')
    # Use disjoint quiet handles to estimate the phase of recurring energy.
    blocks = y[:len(y)//320*320].reshape(-1,320)
    cross = blocks[5:20].mean(0)*blocks[-15:].mean(0)
    energy = np.convolve(np.tile(cross,2),np.ones(64),'valid')[:320]
    phase = int(energy.argmax())
    # Independently find neighboring 96-point windows that map to contiguous
    # source audio despite a 64-point gap. Compare against no-gap alignment.
    n = 96
    power = np.convolve(x*x,np.ones(n),'valid')
    norm = np.sqrt(np.maximum(1,power-np.convolve(x,np.ones(n),'valid')**2/n))
    votes = np.zeros(320, int)
    controls = 0
    for b in range(20,len(blocks)-16):
        best = (0,0)
        for p in range(0,320,8):
            i = 320*b+p
            left, right = y[i-n:i], y[i+64:i+64+n]
            if min(left.std(),right.std()) < 700:
                continue
            def corr(a):
                a = a-a.mean()
                return np.correlate(x,a,'valid')/(np.linalg.norm(a)*norm)
            a = corr(left)
            j = int(a.argmax())
            if a[j]<.78 or j+164>=len(a):
                continue
            r = corr(right)
            gap = r[j+92:j+101].max()
            plain = r[j+156:j+165].max()
            score = min(a[j],gap)
            if score>=.78 and gap-plain>.15 and score>best[0]:
                best = score,p
            if plain>.78 and plain-gap>.15:
                controls += 1
        if best[0]:
            votes[best[1]] += 1
    window = np.array([votes[(np.arange(-24,25)+i)%320].sum() for i in range(320)])
    return dict(quiet_phase=phase, voting_blocks=int(votes.sum()),
                near_quiet=int(window[phase]), opposite=int(window[(phase+160)%320]),
                best_cluster=int(window.max()), peak_offset=(int(window.argmax())-phase+160)%320-160 if votes.sum() else None, plain_windows=controls)


if __name__ == '__main__':
    from audit import samples
    from pathlib import Path
    import sys
    library, source, *clips = map(Path,sys.argv[1:])
    ref = samples(source,library)
    for i, clip in enumerate(clips):
        print(i,compare(ref,samples(clip,library)))
