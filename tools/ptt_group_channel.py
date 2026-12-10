"""Read the visible Xiaomi Intercom group title from the local BlueStacks instance."""
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as XML


ADB = Path("/Applications/BlueStacks.app/Contents/MacOS/hd-adb")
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


def read_channel():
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
