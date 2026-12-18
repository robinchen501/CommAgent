// Generate a clean, disposable API 35 profile. Never import production AVD paths.
use std::{env,fs,io::{self,Write},path::Path,process::Command,thread,time::Duration};

fn profile() -> String {
    format!("AvdId = CommVM\navd.ini.displayname = CommVM\nabi.type = arm64-v8a\nimage.sysdir.1 = system-images/android-35/google_apis/arm64-v8a/\nhw.cpu.arch = arm64\nhw.cpu.ncore = 2\nhw.ramSize = 1536\nhw.lcd.width = 540\nhw.lcd.height = 960\nhw.lcd.density = 210\nhw.audioInput = yes\nhw.audioOutput = yes\nhw.gpu.enabled = yes\nhw.gpu.mode = host\nfastboot.forceColdBoot = yes\n")
}
fn main() -> io::Result<()> {
    let arg = env::args().nth(1).unwrap_or_default();
    if arg == "baseline" {
        for _ in 0..5 {
            let output = Command::new("ps").args(["-axo","pid,rss,%cpu,comm"]).output()?;
            if !output.status.success() {return Err(io::Error::other("ps failed"))}
            let data = String::from_utf8_lossy(&output.stdout);
            let line = data.lines().find(|l| l.ends_with("/qemu-system-aarch64"))
                .ok_or_else(||io::Error::other("no ARM64 emulator"))?;
            let fields:Vec<_> = line.split_whitespace().collect();
            println!("pid={} rss_KiB={} cpu_pct={}",fields[0],fields[1],fields[2]);
            thread::sleep(Duration::from_secs(1));
        }
        return Ok(());
    }
    if arg!="prepare" {return Err(io::Error::other("use baseline or prepare in an empty lab directory"))}
    let dir=Path::new("CommVM.avd");
    fs::create_dir(dir)?;
    fs::File::create_new(dir.join("config.ini"))?.write_all(profile().as_bytes())?;
    writeln!(fs::File::create_new("CommVM.ini")?,"path={}\ntarget=android-35",dir.canonicalize()?.display())
}
