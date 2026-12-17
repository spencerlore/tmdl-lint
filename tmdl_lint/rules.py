# The rules. Each one looks at the model and yields findings.
import re
from dataclasses import dataclass, field

# id, level, why
RULES = [
    ("relationship-missing-column", "error", "A relationship that points at a table or column that is not there does nothing."),
    ("relationship-many-to-many", "error", "A many-to-many join spreads filters in ways that are hard to reason about; a table with one row per key in between is clearer."),
    ("relationship-both-directions", "error", "A two-way filter can make totals ambiguous and slows queries down."),
    ("relationship-inactive", "info", "An inactive relationship only applies inside USERELATIONSHIP, which is easy to forget."),
    ("measure-format", "warn", "A measure with no format string shows the raw number in every visual."),
    ("measure-description", "warn", "A description is what people see when they hover over a measure in the field list."),
    ("duplicate-measure-expression", "warn", "Two measures with the same expression will drift apart when one is changed."),
    ("key-column-visible", "warn", "Join keys in the field list get dragged into visuals instead of the dimension's own columns."),
    ("column-unused", "warn", "A hidden column that nothing refers to still takes memory and refresh time."),
    ("numeric-default-summary", "warn", "Codes, numbers and years get summed by default when dropped into a visual."),
    ("float-type", "warn", "Floating point rounds money; a decimal column keeps it exact."),
    ("date-table", "warn", "Time intelligence functions need a table marked as the date table."),
    ("table-orphan", "warn", "A table with no relationship and no references is not part of the model."),
    ("calculated-column", "info", "A calculated column is worked out at refresh and stored; a measure or the source query is usually cheaper."),
    ("naming", "info", "Names are what people read in the field list, so they should be words and not source column names."),
]
LEVELS = ("error", "warn", "info")
DEFAULT_LEVEL = {rule: level for rule, level, _ in RULES}

KEY_NAME = re.compile(r"(?:^|[ _])(?:key|id)$", re.I)
KEY_CAMEL = re.compile(r"[a-z](?:Key|ID|Id)$")
COUNT_NAME = re.compile(r"(?:^|[ _])(?:key|id|code|number|no|year)$", re.I)
MONEY = {"amount", "price", "cost", "revenue", "sales", "total", "discount", "tax", "margin", "profit", "balance", "fee"}
IGNORE = re.compile(r"^tmdl-lint:\s*ignore\s+(.+)$", re.I)
NUMERIC = ("int64", "double", "decimal")


@dataclass
class Finding:
    rule: str
    object: str
    message: str
    file: str
    line: int
    level: str = ""
    nodes: list = field(default_factory=list, repr=False)

    def key(self):
        return (self.file, self.line, self.rule, self.object)


def keyish(name):
    return bool(KEY_NAME.search(name.strip()) or KEY_CAMEL.search(name.strip()))


def ignored_on(node):
    out = set()
    for line in node.description:
        m = IGNORE.match(line)
        if m:
            out.update(re.split(r"[\s,]+", m[1].strip().lower()))
    for note in node.kids("annotation"):
        if note.name.lower() == "tmdl-lint-ignore" and note.expr:
            out.update(re.split(r"[\s,]+", note.expr.strip().lower()))
    return out


def described(node):
    return any(not IGNORE.match(line) for line in node.description if line)


def check(model):
    def found(rule, thing, message, *also):
        node = thing.node
        return Finding(rule, thing.label, message, node.file, node.line, nodes=[node, *also])

    joined = {}   # column -> True if it is ever the many side of a relationship
    for rel in model.relationships:
        if rel.missing:
            yield found("relationship-missing-column", rel, f"points at {' and '.join(rel.missing)}, which {'is' if len(rel.missing) == 1 else 'are'} not in the model")
        if rel.ends[0][1] and rel.ends[1][1]:
            yield found("relationship-many-to-many", rel, "is many to many; put a table with one row per key between the two")
        if rel.both:
            yield found("relationship-both-directions", rel, "filters in both directions, which can make totals ambiguous and queries slow")
        if not rel.active:
            yield found("relationship-inactive", rel, "is inactive and only applies inside USERELATIONSHIP")
        # A relationship with one bad end still speaks for the end that is there, so one
        # mistake is reported once and not again as an unused column and a loose table.
        for column, many, _ in rel.ends:
            if column is not None:
                joined[column] = joined.get(column, False) or many

    facts = {column.table for column, many in joined.items() if many}
    related = {table for rel in model.relationships for table in rel.tables}

    seen = {}
    for table in model.tables.values():
        tnode = table.node
        for measure in table.measures.values():
            node = measure.node
            if not node.get("formatString") and not node.get("formatStringDefinition"):
                yield found("measure-format", measure, "has no format string, so visuals show the raw number", tnode)
            if not measure.hidden and not described(node):
                yield found("measure-description", measure, "has no description for people browsing the model", tnode)
            same = "".join((node.expr or "").split()).lower()
            if same and same in seen:
                yield found("duplicate-measure-expression", measure, f"has the same expression as {seen[same].label}", tnode)
            elif same:
                seen[same] = measure
            if not measure.hidden:
                yield from naming(measure, tnode, found)

        for column in table.columns.values():
            node, name = column.node, column.name
            is_key = column in joined or node.flag("isKey")
            if not column.hidden and (joined.get(column) or (is_key and keyish(name))):
                yield found("key-column-visible", column, "is a key used to join tables and is not hidden", tnode)
            if column.hidden and not table.hidden and column not in joined and not node.flag("isKey") and (table.name.lower(), name.strip().lower()) not in model.used:
                yield found("column-unused", column, "is hidden and nothing refers to it; remove it to save memory", tnode)
            if not column.hidden and column not in joined and column.type in NUMERIC and COUNT_NAME.search(name.strip()) and (node.get("summarizeBy") or "").lower() != "none":
                yield found("numeric-default-summary", column, "is a number that should never be added up; set summarizeBy to none", tnode)
            if column.type == "double" and MONEY & set(re.split(r"[^a-z]+", name.lower())):
                yield found("float-type", column, "is a floating point number; decimal keeps money exact", tnode)
            if column.calculated and (table in facts or table.measures):
                yield found("calculated-column", column, "is calculated at refresh and stored in the model; a measure or the source query is usually cheaper", tnode)
            if not column.hidden:
                yield from naming(column, tnode, found)

        if table.columns and not table.measures and table not in related and table.name.strip().lower() not in model.words:
            yield found("table-orphan", table, "is not related to anything and nothing refers to it")

    if not any((t.node.get("dataCategory") or "").lower() == "time" for t in model.tables.values()):
        for rel in model.relationships:
            dated = [end for end in rel.ends if end[0] is not None and end[0].type == "datetime"]
            if rel.ok and dated:
                yield Finding("date-table", "model", f"has no table marked as a date table, but {dated[0][2]} joins on a date; mark one so time intelligence works",
                              rel.node.file, rel.node.line, nodes=[rel.node])
                break


def naming(thing, tnode, found):
    if thing.name != thing.name.strip():
        yield found("naming", thing, "has a space at the start or end of its name", tnode)
    elif "_" in thing.name:
        yield found("naming", thing, "still looks like a source name; give it a name people would say", tnode)


# config: {"disable": [...], "levels": {rule: level}, "ignore": {rule or "all": [object, ...]}}
def lint(model, config=None):
    config = config or {}
    off = {r.lower() for r in config.get("disable", [])}
    levels = {**DEFAULT_LEVEL, **{k.lower(): v for k, v in config.get("levels", {}).items()}}
    skip = {k.lower(): [o.lower() for o in v] for k, v in config.get("ignore", {}).items()}
    out = []
    for f in check(model):
        if f.rule in off:
            continue
        hushed = set().union(*(ignored_on(n) for n in f.nodes))
        if f.rule in hushed or "all" in hushed:
            continue
        label = f.object.lower()
        if any(label == o or label.startswith(o + "[") for o in skip.get(f.rule, []) + skip.get("all", [])):
            continue
        f.level = levels[f.rule]
        out.append(f)
    return sorted(out, key=Finding.key)
