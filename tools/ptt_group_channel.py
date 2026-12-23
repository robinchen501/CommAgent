"""Read the visible Xiaomi Intercom group title from the local BlueStacks instance."""
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as XML


import os
import shutil

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".ptt-runtime"
ADB = Path("/Applications/BlueStacks.app/Contents/MacOS/hd-adb")
LAB_USE_LIVE = RUNTIME / "avd-lab/use-live"


def _resolve_lab_adb():
    candidates = [RUNTIME / "voice-lab/api35/sdk/platform-tools/adb"]
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key)
        if val:
            candidates.append(Path(val) / "platform-tools/adb")
    candidates.append(Path.home() / "Library/Android/sdk/platform-tools/adb")
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("adb")
    return Path(found) if found else candidates[0]


LAB_ADB = _resolve_lab_adb()
LAB_PORT = "5059"
LAB_SERIAL = "emulator-5588"
PACKAGE = "com.ifengyu.intercom"
RESOURCE = PACKAGE + ":id/"
DUMP = """p=/data/local/tmp/ptt-channel-$$.xml
trap 'rm -f "$p"' EXIT
uiautomator dump "$p" >/dev/null && cat "$p"
"""


def adb(*args, timeout=5):
    return subprocess.run([ADB, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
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
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=8,
    ).stdout


_GROUP_SLOTS = []       # [(cx, cy), ...] sorted top-to-bottom on the Talk tab
_GROUP_BASE_ORDER = []  # fixed sort_index order of known groups (lowercase)
_CURRENT_TOP_GROUP = None


def invalidate_group_tap_cache():
    global _CURRENT_TOP_GROUP
    _GROUP_SLOTS.clear()
    _GROUP_BASE_ORDER.clear()
    _CURRENT_TOP_GROUP = None


def _bounds_center(bounds_str):
    match = BOUNDS_RE.fullmatch(bounds_str or "")
    if not match:
        return None
    x1, y1, x2, y2 = map(int, match.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def _update_group_tap_cache(layout):
    global _CURRENT_TOP_GROUP
    if not layout.strip().startswith("<"):
        return
    try:
        root = XML.fromstring(layout.strip())
    except XML.ParseError:
        return
    items = []
    for node in root.iter("node"):
        if node.get("resource-id") == RESOURCE + "tv_name":
            text = (node.get("text") or "").strip().lower()
            center = _bounds_center(node.get("bounds") or "")
            if text and center:
                items.append((center[1], center, text))
    if not items:
        return
    items.sort(key=lambda item: item[0])
    _GROUP_SLOTS.clear()
    for _, center, _ in items:
        _GROUP_SLOTS.append(center)
    names = [text for _, _, text in items]
    _CURRENT_TOP_GROUP = names[0]
    rest = names[1:]
    if not _GROUP_BASE_ORDER:
        _GROUP_BASE_ORDER.extend(names)
    else:
        # Preserve fixed sort_index order for non-top rows; only append newly seen groups.
        for g in names:
            if g not in _GROUP_BASE_ORDER:
                _GROUP_BASE_ORDER.append(g)
        # Re-align relative order of `rest` to match what Xiaomi Intercom actually rendered.
        if len(rest) >= 2:
            indices = sorted(_GROUP_BASE_ORDER.index(g) for g in rest if g in _GROUP_BASE_ORDER)
            for idx, g in zip(indices, [g for g in rest if g in _GROUP_BASE_ORDER]):
                _GROUP_BASE_ORDER[idx] = g


def _visible_group_order():
    if not _GROUP_BASE_ORDER:
        return []
    if _CURRENT_TOP_GROUP and _CURRENT_TOP_GROUP in _GROUP_BASE_ORDER:
        return [_CURRENT_TOP_GROUP] + [g for g in _GROUP_BASE_ORDER if g != _CURRENT_TOP_GROUP]
    return list(_GROUP_BASE_ORDER)


def _cached_group_index(wanted):
    visible = _visible_group_order()
    if not wanted or not visible:
        return None
    for idx, name in enumerate(visible):
        if name == wanted:
            return idx
    for idx, name in enumerate(visible):
        if wanted in name:
            return idx
    return None


def _promote_cached_group(idx):
    """Mirror Xiaomi Intercom's UI: entering group at idx makes it the top card;
    all other groups remain in their fixed sort_index order below it."""
    global _CURRENT_TOP_GROUP
    visible = _visible_group_order()
    if 0 <= idx < len(visible):
        _CURRENT_TOP_GROUP = visible[idx]


def _tap_bounds(bounds_str):
    center = _bounds_center(bounds_str)
    if not center:
        return False
    cx, cy = center
    subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", "input", "tap", str(cx), str(cy)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=5,
    )
    return True


def _find_node_bounds(layout, resource_id, predicate):
    if not layout.strip().startswith("<"):
        return None
    root = XML.fromstring(layout.strip())
    for node in root.iter("node"):
        if node.get("resource-id") == resource_id:
            text = (node.get("text") or "").strip()
            if predicate(text):
                return node.get("bounds") or ""
    return None


def _ensure_talk_tab(layout):
    """If currently on Device/Mine tab (no group items visible), tap the bottom '对讲' tab."""
    if _find_node_bounds(layout, RESOURCE + "tv_name", lambda t: bool(t)):
        return layout
    tab_bounds = _find_node_bounds(layout, RESOURCE + "tv_tab_title", lambda t: t == "对讲")
    if tab_bounds and _tap_bounds(tab_bounds):
        time.sleep(0.7)
        return _lab_dump()
    return layout


def switch_lab_group(target_name=None, known_in_group=False, skip_confirm=False, use_cache=True):
    """Switch Android 35 Xiaomi Intercom to target_name (or first recent group if None)."""
    if not LAB_ADB.is_file():
        return False
    wanted = (target_name or "").strip().lower()
    if use_cache and known_in_group and wanted:
        idx = _cached_group_index(wanted)
        if idx is not None and idx < len(_GROUP_SLOTS):
            cx, cy = _GROUP_SLOTS[idx]
            subprocess.run(
                [
                    str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell",
                    f"input keyevent 4 && sleep 0.30 && input tap {cx} {cy}",
                ],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=5,
            )
            _promote_cached_group(idx)
            if skip_confirm:
                return True
    if known_in_group and wanted:
        layout = subprocess.run(
            [
                str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell",
                f"input keyevent 4 && sleep 0.12 && {DUMP}",
            ],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=8,
        ).stdout
    else:
        layout = _lab_dump()
        current = group_title(layout) if layout.strip().startswith("<") else None
        if current:
            if not wanted or wanted in current.strip().lower():
                return True
            subprocess.run(
                [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", "input", "keyevent", "4"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=5,
            )
            time.sleep(0.25)
            layout = _lab_dump()
    if PACKAGE not in layout:
        subprocess.run(
            [
                str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell",
                "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1",
            ],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8,
        )
        for _ in range(5):
            time.sleep(0.5)
            layout = _lab_dump()
            if PACKAGE in layout:
                break
    layout = _ensure_talk_tab(layout)
    _update_group_tap_cache(layout)
    target_bounds = None
    for attempt in range(2):
        if wanted:
            target_bounds = _find_node_bounds(
                layout, RESOURCE + "tv_name",
                lambda t: t.lower() == wanted or wanted in t.lower(),
            )
        else:
            target_bounds = _find_node_bounds(layout, RESOURCE + "tv_name", lambda t: bool(t))
        if target_bounds:
            break
        if attempt == 0:
            time.sleep(0.25)
            layout = _ensure_talk_tab(_lab_dump())
            _update_group_tap_cache(layout)
    if not target_bounds or not _tap_bounds(target_bounds):
        return False
    if wanted:
        idx = _cached_group_index(wanted)
        if idx is not None:
            _promote_cached_group(idx)
    if skip_confirm:
        return True
    for delay in (0.35, 0.45):
        time.sleep(delay)
        after = _lab_dump()
        confirmed = group_title(after) if after.strip().startswith("<") else None
        if confirmed and (not wanted or wanted in confirmed.strip().lower()):
            return True
    return False


def open_lab_intercom_and_group(target_name=None):
    """Launch Xiaomi Intercom in Android 35 and navigate into target_name (or first recent group)."""
    if not LAB_ADB.is_file():
        return {"detail": "未找到实验模拟器的 adb 工具"}
    subprocess.run(
        [
            str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell",
            "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1",
        ],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8,
    )
    for _ in range(5):
        time.sleep(0.8)
        layout = _lab_dump()
        if PACKAGE in layout:
            break
    switch_lab_group(target_name)
    return read_lab_channel()


def read_lab_channel():
    if not LAB_ADB.is_file():
        return {"detail": "未找到实验模拟器的 adb 工具"}
    found = False
    for attempt in range(3):
        out = subprocess.run(
            [str(LAB_ADB), "-P", LAB_PORT, "devices"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=8,
        ).stdout
        if re.search(rf"^{re.escape(LAB_SERIAL)}\s+device(?:\s|$)", out, flags=re.M):
            found = True
            break
        if attempt < 2:
            time.sleep(0.6)
    if not found:
        return {"detail": f"未连接到 CommVM（{LAB_SERIAL}）"}
    title = None
    for attempt in range(2):
        try:
            layout = _lab_dump()
            title = group_title(layout) if layout.strip().startswith("<") else None
            if title:
                break
        except (subprocess.SubprocessError, XML.ParseError):
            pass
        if attempt == 0:
            time.sleep(0.5)
    return {"name": title} if title else {"detail": "请在 Android 35 模拟器中打开小米对讲机群聊后刷新"}


def read_channel():
    if LAB_USE_LIVE.is_file():
        return read_lab_channel()
    if not ADB.is_file():
        return {"detail": "未找到 BlueStacks 的设备连接工具"}
    devices = connected_devices()
    if not devices:
        subprocess.run([ADB, "connect", "127.0.0.1:5555"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=4)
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
        if len(sys.argv) >= 2 and sys.argv[1] == "--open-group":
            wanted_group = sys.argv[2] if len(sys.argv) >= 3 else None
            result = open_lab_intercom_and_group(wanted_group)
        else:
            result = read_channel()
    except (OSError, subprocess.SubprocessError, XML.ParseError):
        result = {"detail": "未读到模拟器界面，请稍后刷新通道"}
    print(json.dumps(result, ensure_ascii=False))
