"""Assemble locally transcribed PTT utterances into one explicitly ended command."""
import argparse
import json
import re
import sys
import unicodedata


def trim_terminal_punctuation(text):
    """Strip whitespace and Unicode punctuation at the end of recognized speech."""
    while text and (text[-1].isspace() or unicodedata.category(text[-1]).startswith("P")):
        text = text[:-1]
    return text


_NUMBER = r"(?:[1-9][0-9]{0,2}|[一二两三四五六七八九十百零]{1,5})"
_DIGITS = dict(zip("零一二三四五六七八九", range(10)), 两=2)
_CHINESE_NUMBER = re.compile(
    r"(?:(?P<hundred>[一二两三四五六七八九])百)?"
    r"(?:(?P<ten>[一二三四五六七八九]?)十)?"
    r"(?P<zero>零)?(?P<one>[一二两三四五六七八九])?"
)


def spoken_count(value):
    value = unicodedata.normalize("NFKC", value)
    if re.fullmatch(r"[1-9][0-9]{0,2}", value):
        return int(value)
    match = _CHINESE_NUMBER.fullmatch(value)
    if not match:
        return 0
    hundred, ten, zero, one = match.groups()
    if (ten == "" and hundred) or (zero and (not hundred or ten is not None or not one)):
        return 0
    if hundred and one and ten is None and not zero:
        return 0
    tens = _DIGITS.get(ten, 1) if ten is not None else 0
    return 100 * _DIGITS.get(hundred, 0) + 10 * tens + _DIGITS.get(one, 0)


def clean_phrase(text):
    return unicodedata.normalize("NFKC", trim_terminal_punctuation(text.strip()))


class VoiceShortcuts:
    def __init__(self, delete="", remove_last="", clear="", undo=""):
        self.remove_last = clean_phrase(remove_last)
        self.clear = clean_phrase(clear)
        self.undo = clean_phrase(undo)
        self.last_edit = None
        self.delete = None
        if delete.strip():
            parts = clean_phrase(delete).split("{数字}")
            if len(parts) != 2 or not all(parts):
                raise ValueError("删除口令需包含一个 {数字}，前后都要有文字")
            self.delete = re.compile(re.escape(parts[0]) + rf"\s*({_NUMBER})\s*" + re.escape(parts[1]))

    def recognize(self, text):
        spoken = clean_phrase(text)
        if not spoken:
            return None
        if spoken == self.undo:
            return {"kind": "undo", "count": 0}
        if spoken == self.clear:
            return {"kind": "clear", "count": 0}
        if spoken == self.remove_last:
            return {"kind": "remove_last", "count": 0}
        match = self.delete.fullmatch(spoken) if self.delete else None
        count = spoken_count(match[1]) if match else 0
        return {"kind": "delete", "count": count} if count else None

    def apply(self, commands, text):
        action = self.recognize(text)
        if action is None:
            return None
        kind = action["kind"]
        if kind == "undo":
            edit, self.last_edit = self.last_edit, None
            if edit is None or commands.pending != edit[1]:
                return "没有可撤销的语音编辑"
            commands.pending[:] = edit[0]
            return "已撤销上一次语音编辑"
        if not commands.pending:
            return "缓冲区为空"
        before = commands.pending.copy()
        if kind == "clear":
            commands.pending.clear()
            message = "已清空待发送文字"
        elif kind == "remove_last":
            commands.pending.pop()
            message = "已删除上一段"
        else:
            message = self.delete_characters(commands.pending, action["count"])
        self.last_edit = (before, commands.pending.copy())
        return message

    @staticmethod
    def delete_characters(pending, count):
        remaining = count
        while remaining and pending:
            last = pending.pop()
            if len(last) > remaining:
                pending.append(last[:-remaining])
                remaining = 0
            else:
                remaining -= len(last)
        return f"已删除 {count - remaining} 个字"


class CommandBuffer:
    def __init__(self, end_phrase="完毕"):
        self.end_phrase = trim_terminal_punctuation(end_phrase.strip())
        if not self.end_phrase:
            raise ValueError("An ending phrase is required")
        self.pending = []

    def split_ending(self, transcription):
        text = transcription.strip()
        spoken = trim_terminal_punctuation(text)
        if not spoken.endswith(self.end_phrase):
            return text, False
        prefix = spoken[:-len(self.end_phrase)]
        if prefix and not (prefix[-1].isspace() or unicodedata.category(prefix[-1]).startswith("P")):
            return text, False
        return trim_terminal_punctuation(prefix), True

    def accept(self, transcription):
        """Return a completed command once, or None while more speech is expected."""
        content, ended = self.split_ending(transcription)
        if content:
            self.pending.append(content)
        if not ended:
            return None
        command = "\n".join(self.pending)
        self.pending.clear()
        return command or None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end-phrase", default="完毕")
    parser.add_argument("--classify-shortcut", action="store_true")
    parser.add_argument("--delete-phrase", default="")
    parser.add_argument("--remove-last-phrase", default="")
    parser.add_argument("--clear-phrase", default="")
    parser.add_argument("--undo-phrase", default="")
    arguments = parser.parse_args()
    if arguments.classify_shortcut:
        shortcuts = VoiceShortcuts(arguments.delete_phrase, arguments.remove_last_phrase, arguments.clear_phrase, arguments.undo_phrase)
        print(json.dumps(shortcuts.recognize(sys.stdin.read()), ensure_ascii=False))
        return
    commands = CommandBuffer(arguments.end_phrase)
    for text in sys.stdin:
        command = commands.accept(text)
        if command is not None:
            print(json.dumps({"command": command}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
