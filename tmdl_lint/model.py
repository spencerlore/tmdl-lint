# Turns the parsed tree into the things the rules ask about: tables, columns,
# measures, relationships, and which columns the DAX in the model refers to.
import re
from .parser import read_name

REF_PART = re.compile(r"[^\s.=:']+")
STRINGS = re.compile(r'"(?:[^"]|"")*"')
COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*|--[^\n]*", re.S)
QUALIFIED = re.compile(r"(?:'((?:[^']|'')+)'|([A-Za-z_][A-Za-z0-9_]*))\s*\[([^\]]+)\]")
BRACKETS = re.compile(r"\[([^\]]+)\]")
QUOTED = re.compile(r"'((?:[^']|'')+)'")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def low(text):
    return text.strip().lower()


class Column:
    def __init__(self, table, node):
        self.table, self.node, self.name = table, node, node.name
        self.type = low(node.get("dataType", ""))
        self.hidden = node.flag("isHidden") or table.hidden
        self.calculated = node.expr is not None
        self.label = f"{table.name}[{node.name}]"


class Measure:
    def __init__(self, table, node):
        self.table, self.node, self.name = table, node, node.name
        self.hidden = node.flag("isHidden")
        self.label = f"{table.name}[{node.name}]"


class Table:
    def __init__(self, node):
        self.node, self.name = node, node.name
        self.hidden = node.flag("isHidden")
        self.columns, self.measures = {}, {}
        self.label = node.name

    def add(self, node):
        for c in node.kids("column"):
            self.columns.setdefault(low(c.name), Column(self, c))
        for m in node.kids("measure"):
            self.measures.setdefault(low(m.name), Measure(self, m))
        self.node.children += [c for c in node.children if node is not self.node]


# 'Sales'.'Product Key' or Sales.'Product Key' -> ("Sales", "Product Key")
def split_ref(text):
    first = read_name(text.strip(), REF_PART)
    if not first or not first[1].startswith("."):
        return None
    second = read_name(first[1][1:], REF_PART)
    return (first[0], second[0]) if second and not second[1].strip() else None


class Relationship:
    def __init__(self, model, node):
        self.node = node
        self.ends, self.missing, self.tables = [], [], []
        for key, default in (("fromColumn", "many"), ("toColumn", "one")):
            raw = node.get(key)
            ref = split_ref(raw) if raw else None
            table = model.tables.get(low(ref[0])) if ref else None
            column = table.columns.get(low(ref[1])) if table else None
            if table:
                self.tables.append(table)
            if column is None:
                self.missing.append(f"{ref[0]}[{ref[1]}]" if ref else f"nothing ({key} is {'unreadable' if raw else 'not set'})")
            many = low(node.get(key.replace("Column", "Cardinality"), default)) == "many"
            self.ends.append((column, many, f"{ref[0]}[{ref[1]}]" if ref else "?"))
        self.both = low(node.get("crossFilteringBehavior", "")) == "bothdirections"
        self.active = not (node.get("isActive") is not None and low(node.get("isActive")) == "false")
        self.label = f"{self.ends[0][2]} -> {self.ends[1][2]}"

    @property
    def ok(self):
        return not self.missing


def clean_dax(expr):
    return COMMENTS.sub(" ", STRINGS.sub(" ", expr))


class Model:
    def __init__(self, nodes):
        self.nodes = nodes
        self.tables = {}
        for node in nodes:
            if node.type == "table" and (not node.ref or node.children):
                table = self.tables.setdefault(low(node.name), Table(node))
                table.add(node)
        self.relationships = [Relationship(self, n) for n in nodes if n.type == "relationship" and not n.ref]
        self.used = set()     # (table, column), lower-cased, that some DAX or setting refers to
        self.words = set()    # every table-like name that appears in DAX
        for table in self.tables.values():
            for node in table.node.children:
                if node.type in ("measure", "column", "calculationitem") and node.expr is not None:
                    self.scan(node.expr, table)
                for key in ("formatStringDefinition", "detailRowsDefinition"):
                    if node.get(key):
                        self.scan(node.get(key), table)
                if node.type == "partition" and low(node.expr or "") == "calculated" and node.get("source"):
                    self.scan(node.get("source"), table)
                if node.type == "column" and node.get("sortByColumn"):
                    got = read_name(node.get("sortByColumn"))
                    if got:
                        self.used.add((low(table.name), low(got[0])))
                if node.type == "hierarchy":
                    for level in node.kids("level"):
                        if level.get("column"):
                            got = read_name(level.get("column"))
                            if got:
                                self.used.add((low(table.name), low(got[0])))
        for role in (n for n in nodes if n.type == "role"):
            for perm in role.kids("tablepermission"):
                owner = self.tables.get(low(perm.name))
                if perm.expr and owner:
                    self.scan(perm.expr, owner)

    def scan(self, expr, table):
        text = clean_dax(expr)
        for m in QUALIFIED.finditer(text):
            self.used.add((low((m[1] or m[2]).replace("''", "'")), low(m[3])))
        # a bare [Name] means a column of the table the expression lives in (or a measure)
        for m in BRACKETS.finditer(QUALIFIED.sub(" ", text)):
            self.used.add((low(table.name), low(m[1])))
        self.words.update(low(m[1].replace("''", "'")) for m in QUOTED.finditer(text))
        self.words.update(low(m[0]) for m in IDENT.finditer(text))
