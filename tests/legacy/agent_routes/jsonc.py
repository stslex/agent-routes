"""Read global JSONC settings and insert one key without rewriting user content."""

import json
import re

_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/', re.DOTALL)


def _members(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _invalid(_):
    raise ValueError("Invalid JSON number")


def _parse(text):
    # Blanking comments keeps offsets identical, including inside nested objects.
    def blank(match):
        if match[0].startswith('"'):
            return match[0]
        return re.sub(r"[^\r\n]", " ", match[0])

    raw = _TOKEN.sub(blank, text)

    def trailing(match):
        if match[0] != ",":
            return match[0]
        i = match.start() - 1
        while i >= 0 and raw[i] in " \t\r\n":
            i -= 1
        if i < 0 or raw[i] in "{[,":
            raise ValueError("Missing JSON member")
        return " "

    raw = re.sub(r'"(?:\\.|[^"\\])*"|,(?=[ \t\r\n]*[}\]])', trailing, raw)
    data = json.loads(raw, object_pairs_hook=_members, parse_constant=_invalid)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")  # noqa: TRY004 - invalid JSON document
    return data, raw


def loads(text: str) -> dict:
    return _parse(text)[0]


def insert(text: str, path: tuple[str, ...], value: dict) -> str:
    obj, raw = _parse(text)
    decoder = json.JSONDecoder()

    def skip(i):
        return re.compile(r"\s*").match(raw, i).end()

    start = skip(0)
    for index, name in enumerate(path):
        if name not in obj:
            for key in reversed(path[index + 1 :]):
                value = {key: value}
            break
        if not isinstance(obj[name], dict):
            raise ValueError("Expected a JSON object")  # noqa: TRY004 - invalid JSON member
        obj = obj[name]
        i = skip(start + 1)
        while True:
            key, end = decoder.raw_decode(raw, i)
            start = skip(skip(end) + 1)
            if key == name:
                break
            _, end = decoder.raw_decode(raw, start)
            i = skip(skip(end) + 1)
    else:
        raise ValueError("Entry already exists")

    newline = "\r\n" if "\r\n" in text else "\n"
    indent = "  " * (index + 1)
    entry = json.dumps(name) + ": " + json.dumps(value, indent=2)
    entry = newline + indent + entry.replace("\n", newline + indent)
    entry += "," if obj else newline + indent[:-2]
    result = text[: start + 1] + entry + text[start + 1 :]
    loads(result)
    return result
