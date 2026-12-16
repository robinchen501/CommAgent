// Raw 8 kHz mono PCM16LE. One stream per utterance. No device access.
use std::io::{self, Read, Write};
use std::time::{Duration, Instant};
use std::thread;

const BYTES: usize = 320;
const PERIOD: Duration = Duration::from_millis(20);
const LEAD: Duration = Duration::from_millis(16);

fn pump(mut src: impl Read, mut emit: impl FnMut(&[u8; BYTES]) -> io::Result<()>) -> io::Result<usize> {
    let mut buf = [0u8; BYTES];
    let mut used = 0;
    loop {
        match src.read(&mut buf[used..]) {
            Ok(0) => break,
            Ok(n) => used += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        }
        if used == BYTES {
            emit(&buf)?;
            used = 0;
        }
    }
    if used % 2 != 0 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "partial PCM sample"));
    }
    if used == 0 { return Ok(0); }
    buf[used..].fill(0);
    emit(&buf)?;
    Ok((BYTES-used)/2)
}

// Resume at a new epoch after a stall instead of dumping overdue frames.
fn deadline_next(target: Duration, sent: Duration) -> Duration {
    (target + PERIOD).max(sent + PERIOD/2)
}

fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let paced = match args.as_slice() {
        [mode] if mode == "--paced" => true,
        [mode] if mode == "--batch" => false,
        _ => return Err(io::Error::new(io::ErrorKind::InvalidInput,"use --paced or --batch")),
    };
    let mut out = io::stdout().lock();
    let start = Instant::now();
    let mut target = None;
    let mut frames = 0u64;
    let mut stalls = 0u64;
    let mut worst = Duration::ZERO;
    let padding = pump(io::stdin().lock(), |frame| {
        let due = target.unwrap_or_else(|| start.elapsed() + LEAD);
        if paced {
            let wait = due.saturating_sub(start.elapsed());
            if !wait.is_zero() { thread::sleep(wait); }
        }
        out.write_all(frame)?;
        out.flush()?;
        if paced {
            let sent = start.elapsed();
            let late = sent.saturating_sub(due);
            worst = worst.max(late);
            if late >= PERIOD { stalls += 1; }
            target = Some(deadline_next(due, sent));
        }
        frames += 1;
        Ok(())
    })?;
    eprintln!("frames={frames} pad_samples={padding} stalls={stalls} max_late_us={}",worst.as_micros());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    struct Chunks<'a>(&'a [u8],usize);
    impl Read for Chunks<'_> {
        fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            let n = buf.len().min(self.1);
            self.0.read(&mut buf[..n])
        }
    }
    #[test]
    fn boundaries() {
        let data: Vec<_> = (0..480000).flat_map(|i| (i as i16).to_le_bytes()).collect();
        for chunk in [1, 7, 256, 319, 320, 512, 1920] {
            let mut out = vec![];
            let pad = pump(Chunks(&data,chunk), |b| { out.extend_from_slice(b); Ok(()) }).unwrap();
            assert_eq!(pad,0);
            assert_eq!(out,data);
        }
    }
    #[test]
    fn tails() {
        for len in 0..640 {
            let mut out = vec![];
            let result = pump(&vec![3;len][..], |b| { out.extend_from_slice(b); Ok(()) });
            if len%2 != 0 { assert!(result.is_err()); continue; }
            assert_eq!(out.len(),len+2*result.unwrap());
            assert_eq!(out.len(),len.div_ceil(BYTES)*BYTES);
            assert!(out[..len].iter().all(|&v| v==3));
            assert!(out[len..].iter().all(|&v| v==0));
        }
    }
    #[test]
    fn stall() {
        assert_eq!(deadline_next(PERIOD, PERIOD*6), PERIOD*6+PERIOD/2);
        assert_eq!(deadline_next(PERIOD, PERIOD+PERIOD/8), PERIOD*2);
    }
    #[test]
    fn broken_sink() {
        let e = pump(&[1;640][..], |_| Err(io::ErrorKind::BrokenPipe.into())).unwrap_err();
        assert_eq!(e.kind(),io::ErrorKind::BrokenPipe);
    }
}
