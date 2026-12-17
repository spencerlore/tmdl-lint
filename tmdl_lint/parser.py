# Reads TMDL text into a tree of objects. It knows the shape of the language
# (declarations, properties, expressions, descriptions) and nothing about what
# a table or a measure means; model.py does that.
import re
from dataclasses import dataclass, field

WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
BARE_NAME = re.compile(r"[^\s=:]+")


class ParseError(Exception):
    def __init__(self, file, line, message):
        super().__init__(f"{file}:{line}: {message}")
        self.file, self.line, self.message = file, line, message


@dataclass
class Node:
    type: str
    name: str
    file: str
    line: int
    level: int
    ref: bool = False
    expr: str | None = None
    description: list = field(default_factory=list)
    props: dict = field(default_factory=dict)   # lower-cased key -> text
    children: list = field(default_factory=list)

    def get(self, key, default=None):
        return self.props.get(key.lower(), default)

    def flag(self, key):
        value = self.props.get(key.lower())
        return value is not None and value.lower() != "false"

    def kids(self, type):
        return [c for c in self.children if c.type == type]


# A name is bare, or in single quotes with '' for a quote inside it.
# Returns the name and the rest of the text, or None if a quote never closes.
def read_name(text, bare=BARE_NAME):
    if text.startswith("'"):
        out, i = [], 1
        while i < len(text):
            if text[i] == "'":
                if text[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), text[i + 1:]
            out.append(text[i])
            i += 1
        return None
    m = bare.match(text)
    return (m[0], text[m.end():]) if m else None


def unquote(value):
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1].replace('""', '"')
    return value


def dedent(lines):
    leads = [len(l) - len(l.lstrip()) for l in lines if l.strip()]
    cut = min(leads) if leads else 0
    return "\n".join(l[cut:].rstrip() for l in lines).strip("\n")


def parse(text, file="model.tmdl"):
    lines = text.splitlines()
    # Tabs are one level each. For spaces the unit is the smallest indent in the file.
    spaces = [len(l) - len(l.lstrip(" ")) for l in lines if l.strip() and l[0] == " "]
    unit = min(spaces) if spaces else 4

    def level_of(raw):
        lead = raw[:len(raw) - len(raw.lstrip())]
        return lead.count("\t") + lead.count(" ") // unit

    roots, stack, pending = [], [], []
    i = 0

    # The lines of a multi-line expression: everything at least `deep` levels in, plus
    # blank lines between them. Starts at line i and returns the text.
    def block(deep):
        nonlocal i
        taken = []
        while i < len(lines) and (not lines[i].strip() or level_of(lines[i]) >= deep):
            taken.append(lines[i])
            i += 1
        while taken and not taken[-1].strip():
            taken.pop()
            i -= 1
        return dedent(taken)

    def expression(first, deep, n):
        nonlocal i
        if first.startswith("```"):
            if len(first) > 3 and first.endswith("```"):
                return first[3:-3].strip()
            start = i
            while i < len(lines) and lines[i].strip() != "```":
                i += 1
            if i == len(lines):
                raise ParseError(file, n, "the ``` that opens here is never closed")
            cut = len(lines[i]) - len(lines[i].lstrip())
            i += 1
            return "\n".join(l[cut:].rstrip() if not l[:cut].strip() else l.strip() for l in lines[start:i - 1]).strip("\n")
        more = block(deep)
        return (first + "\n" + more).strip("\n") if more else first

    while i < len(lines):
        raw, n = lines[i], i + 1
        i += 1
        t = raw.strip()
        if not t:
            pending = []
            continue
        if t.startswith("///"):
            pending.append(t[3:].strip())
            continue
        if t.startswith("//"):
            continue
        lv = level_of(raw)
        m = WORD.match(t)
        if not m:
            raise ParseError(file, n, f"cannot read this line: {t}")
        word, rest = m[0], t[m.end():]
        after = rest.lstrip()
        while stack and stack[-1].level >= lv:
            stack.pop()

        if after[:1] in (":", "="):
            pending = []
            if not stack:
                raise ParseError(file, n, f"{word} is not inside any object")
            owner, key = stack[-1], word.lower()
            if key in owner.props:
                raise ParseError(file, n, f"{word} is set twice on {owner.type} {owner.name}".rstrip())
            value = after[1:].strip()
            owner.props[key] = unquote(value) if after[0] == ":" else expression(value, lv + 1, n)
            continue

        # A word on its own is a true/false property, unless the lines under it are
        # indented further: then it is an object with no name (database, calculationGroup).
        if not after:
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            nested = j < len(lines) and level_of(lines[j]) > lv
            if stack and not nested:
                pending = []
                if word.lower() in stack[-1].props:
                    raise ParseError(file, n, f"{word} is set twice on {stack[-1].type} {stack[-1].name}".rstrip())
                stack[-1].props[word.lower()] = "true"
                continue
            node = Node(word.lower(), "", file, n, lv, description=pending)
        else:
            if rest[0] not in " \t":
                raise ParseError(file, n, f"cannot read this line: {t}")
            ref = word.lower() == "ref"
            if ref:
                m = WORD.match(after)
                if not m:
                    raise ParseError(file, n, "ref needs an object type and a name")
                word, after = m[0], after[m.end():].lstrip()
            got = read_name(after)
            if got is None:
                raise ParseError(file, n, "a name in single quotes is never closed" if after.startswith("'") else f"{word} needs a name")
            name, tail = got[0], got[1].lstrip()
            node = Node(word.lower(), name, file, n, lv, ref=ref, description=pending)
            if tail.startswith("="):
                node.expr = expression(tail[1:].strip(), lv + 2, n)
            elif tail:
                raise ParseError(file, n, f"unexpected text after the name: {tail}")
        pending = []
        (stack[-1].children if stack else roots).append(node)
        stack.append(node)
    return roots
