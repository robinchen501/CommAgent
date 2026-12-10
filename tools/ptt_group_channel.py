"""Read the visible Xiaomi Intercom group title from the local BlueStacks instance."""
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as XML


ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".ptt-runtime"
ADB = Path("/Applications/BlueStacks.app/Contents/MacOS/hd-adb")
LAB_USE_LIVE = RUNTIME / "avd-lab/use-live"
LAB_ADB = RUNTIME / "avd-lab/sdk/platform-tools/adb"
LAB_PORT = "5039"
LAB_SERIAL = "emulator-5566"
PACKAGE = "com.ifengyu.intercom"
RESOURCE = PACKAGE + ":id/"
DUMP = """p=/data/local/tmp/ptt-channel-$$.xml
trap 'rm -f "$p"' EXIT
uiautomator dump "$p" >/dev/null && cat "$p"
"""


def adb(*args, timeout=5):
    return subprocess.run([ADB, *args], capture_output=True, text=True,
                          check=True, timeout=timeout).stdout


def group_title(layout):
    root = XML.fromstring(layout.strip())
    toolbar_ids = {RESOURCE + "talk_container", RESOURCE + "topbar", RESOURCE + "subTitle"}
    nodes = [node for node in root.iter("node") if node.get("package") == PACKAGE]
    if not toolbar_ids.issubset({node.get("resource-id") for node in nodes}):
        return None
    for node in nodes:
        if node.get("resource-id") == RESOURCE + "topbar":
            title = next((item.get("text", "").strip() for item in node.iter("node")
                          if item.get("resource-id") == RESOURCE + "title"), "")
            return title or None
    return None


DEVICE_PATTERN = r"^((?:emulator-\d+|127\.0\.0\.1:\d+|localhost:\d+))\s+device(?:\s|$)"


def connected_devices():
    return re.findall(DEVICE_PATTERN, adb("devices"), flags=re.M)


BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def _lab_dump():
    return subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", DUMP],
        capture_output=True, text=True, check=True, timeout=8,
    ).stdout


def switch_lab_group(target_name):
    """Switch Android 35 Xiaomi Intercom to target_name using live UI XML (no hardcoded coords)."""
    if not LAB_ADB.is_file():
        return False
    wanted = target_name.strip().lower()
    if not wanted:
        return False
    layout = _lab_dump()
    current = group_title(layout) if layout.strip().startswith("<") else None
    if current and current.strip().lower() == wanted:
        return True
    if current is not None:
        subprocess.run(
            [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", "input", "keyevent", "4"],
            capture_output=True, text=True, check=True, timeout=5,
        )
        import time
        time.sleep(0.55)
        layout = _lab_dump()
    if not layout.strip().startswith("<"):
        return False
    root = XML.fromstring(layout.strip())
    target_bounds = None
    for node in root.iter("node"):
        if node.get("resource-id") == RESOURCE + "tv_name":
            if (node.get("text") or "").strip().lower() == wanted:
                target_bounds = node.get("bounds") or ""
                break
    match = BOUNDS_RE.fullmatch(target_bounds or "")
    if not match:
        return False
    x1, y1, x2, y2 = map(int, match.groups())
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", "input", "tap", str(cx), str(cy)],
        capture_output=True, text=True, check=True, timeout=5,
    )
    import time
    time.sleep(0.6)
    after = _lab_dump()
    confirmed = group_title(after) if after.strip().startswith("<") else None
    return bool(confirmed and confirmed.strip().lower() == wanted)


def read_lab_channel():
    if not LAB_ADB.is_file():
        return {"detail": "未找到实验模拟器的 adb 工具"}
    out = subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "devices"],
        capture_output=True, text=True, check=True, timeout=5,
    ).stdout
    if not re.search(rf"^{re.escape(LAB_SERIAL)}\s+device(?:\s|$)", out, flags=re.M):
        return {"detail": f"未连接到 Android 35 实验模拟器（{LAB_SERIAL}）"}
    layout = _lab_dump()
    title = group_title(layout) if layout.strip().startswith("<") else None
    return {"name": title} if title else {"detail": "请在 Android 35 模拟器中打开小米对讲机群聊后刷新"}


def read_channel():
    if LAB_USE_LIVE.is_file():
        return read_lab_channel()
    if not ADB.is_file():
        return {"detail": "未找到 BlueStacks 的设备连接工具"}
    devices = connected_devices()
    if not devices:
        subprocess.run([ADB, "connect", "127.0.0.1:5555"], capture_output=True, text=True, timeout=4)
        devices = connected_devices()
    if not devices:
        return {"detail": "未连接到本机 BlueStacks 模拟器"}
    if len(devices) != 1:
        return {"detail": "检测到多个模拟器，无法确认所用通道"}
    layout = adb("-s", devices[0], "shell", DUMP, timeout=8)
    title = group_title(layout) if layout.strip().startswith("<") else None
    return {"name": title} if title else {"detail": "请在模拟器中打开小米对讲机群聊后刷新"}


if __name__ == "__main__":
    try:
        result = read_channel()
    except (OSError, subprocess.SubprocessError, XML.ParseError):
        result = {"detail": "未读到模拟器界面，请稍后刷新通道"}
    print(json.dumps(result, ensure_ascii=False))
