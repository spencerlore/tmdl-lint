import unittest

from tmdl_lint import ParseError, parse


def one(text):
    nodes = parse(text)
    assert len(nodes) == 1, nodes
    return nodes[0]


class Declarations(unittest.TestCase):
    def test_type_and_name(self):
        t = one("table Sales\n")
        self.assertEqual((t.type, t.name, t.line), ("table", "Sales", 1))

    def test_quoted_names_with_a_quote_inside(self):
        t = one("table 'Sales ''West'''\n\tcolumn 'Net Price'\n")
        self.assertEqual(t.name, "Sales 'West'")
        self.assertEqual(t.children[0].name, "Net Price")

    def test_types_and_keywords_in_any_case(self):
        t = one("TABLE Sales\n\tColumn Qty\n\t\tDATATYPE: Int64\n\t\tISHIDDEN\n")
        col = t.kids("column")[0]
        self.assertEqual(col.get("dataType"), "Int64")
        self.assertTrue(col.flag("isHidden"))

    def test_children_by_indentation(self):
        t = one("table Date\n\thierarchy Calendar\n\t\tlevel Year\n\t\t\tcolumn: Year\n\tcolumn Year\n")
        self.assertEqual([c.type for c in t.children], ["hierarchy", "column"])
        self.assertEqual(t.children[0].children[0].get("column"), "Year")

    def test_ref_lines(self):
        nodes = parse("model Model\n\tculture: en-US\n\nref table Sales\nref table 'Old Targets'\n")
        self.assertEqual([(n.type, n.name, n.ref) for n in nodes],
                         [("model", "Model", False), ("table", "Sales", True), ("table", "Old Targets", True)])

    def test_an_object_with_no_name(self):
        nodes = parse("database\n\tcompatibilityLevel: 1567\n")
        self.assertEqual((nodes[0].type, nodes[0].name, nodes[0].get("compatibilityLevel")), ("database", "", "1567"))


class Properties(unittest.TestCase):
    def test_values_are_trimmed_and_unquoted(self):
        c = one('table T\n\tcolumn C\n\t\tsourceColumn:   "Net Price"  \n\t\tdisplayFolder: " My ""Best"" Ones"\n').children[0]
        self.assertEqual(c.get("sourceColumn"), "Net Price")
        self.assertEqual(c.get("displayFolder"), ' My "Best" Ones')

    def test_bare_word_is_true_and_false_can_be_spelled_out(self):
        c = one("table T\n\tcolumn C\n\t\tisHidden\n\t\tisAvailableInMdx: false\n").children[0]
        self.assertTrue(c.flag("isHidden"))
        self.assertFalse(c.flag("isAvailableInMdx"))
        self.assertFalse(c.flag("isKey"))

    def test_a_property_after_a_child_goes_back_to_the_parent(self):
        t = one("table T\n\tcolumn C\n\t\tdataType: string\n\tisHidden\n")
        self.assertTrue(t.flag("isHidden"))
        self.assertFalse(t.children[0].flag("isHidden"))


class Expressions(unittest.TestCase):
    def test_on_one_line(self):
        m = one("table T\n\tmeasure Total = SUM(T[Qty])\n\t\tformatString: #,0\n").children[0]
        self.assertEqual(m.expr, "SUM(T[Qty])")
        self.assertEqual(m.get("formatString"), "#,0")

    def test_on_the_lines_below(self):
        m = one("table T\n\tmeasure Total =\n\t\t\tVAR x = 1\n\n\t\t\tRETURN\n\t\t\t\tx\n\t\tformatString: 0\n").children[0]
        self.assertEqual(m.expr, "VAR x = 1\n\nRETURN\n\tx")
        self.assertEqual(m.get("formatString"), "0")

    def test_between_backticks_nothing_is_read_as_tmdl(self):
        m = one("table T\n\tmeasure Total = ```\n\t\t\tVAR x = 1\n\t\t\tformatString: nope\n\t\t\t```\n\t\tformatString: 0\n").children[0]
        self.assertEqual(m.expr, "VAR x = 1\nformatString: nope")
        self.assertEqual(m.get("formatString"), "0")

    def test_an_expression_property(self):
        p = one("table T\n\tpartition P = m\n\t\tmode: import\n\t\tsource =\n\t\t\t\tlet\n\t\t\t\t\tS = 1\n\t\t\t\tin\n\t\t\t\t\tS\n").children[0]
        self.assertEqual(p.expr, "m")
        self.assertEqual(p.get("source"), "let\n\tS = 1\nin\n\tS")
        self.assertEqual(p.get("mode"), "import")

    def test_a_calculated_column(self):
        c = one("table T\n\tcolumn Double = T[Qty] * 2\n\t\tdataType: int64\n").children[0]
        self.assertEqual((c.type, c.expr), ("column", "T[Qty] * 2"))


class Descriptions(unittest.TestCase):
    def test_lines_above_an_object(self):
        t = one("/// The fact table.\n/// One row per line.\ntable T\n\t/// Units.\n\tmeasure Q = 1\n")
        self.assertEqual(t.description, ["The fact table.", "One row per line."])
        self.assertEqual(t.children[0].description, ["Units."])

    def test_a_blank_line_cuts_it_loose(self):
        self.assertEqual(one("/// Not attached.\n\ntable T\n").description, [])


class Whitespace(unittest.TestCase):
    TABS = "table T\n\tmeasure M =\n\t\t\tSUM(T[Q])\n\t\tformatString: 0\n\tcolumn Q\n\t\tdataType: int64\n"

    def shape(self, text):
        t = one(text)
        return [(c.type, c.name, c.expr, dict(c.props)) for c in t.children]

    def test_spaces_read_the_same_as_tabs(self):
        for unit in ("    ", "  "):
            self.assertEqual(self.shape(self.TABS.replace("\t", unit)), self.shape(self.TABS))

    def test_windows_line_endings(self):
        self.assertEqual(self.shape(self.TABS.replace("\n", "\r\n")), self.shape(self.TABS))


class Errors(unittest.TestCase):
    def fails(self, text, line, words):
        with self.assertRaises(ParseError) as c:
            parse(text, "tables/T.tmdl")
        self.assertEqual((c.exception.file, c.exception.line), ("tables/T.tmdl", line))
        self.assertIn(words, str(c.exception))
        self.assertTrue(str(c.exception).startswith(f"tables/T.tmdl:{line}: "))

    def test_property_with_no_object(self):
        self.fails("dataType: int64\n", 1, "not inside any object")

    def test_same_property_twice(self):
        self.fails("table T\n\tcolumn C\n\t\tdataType: int64\n\t\tdataType: string\n", 4, "set twice")

    def test_quote_never_closed(self):
        self.fails("table T\n\tcolumn 'Net Price\n", 2, "never closed")

    def test_backticks_never_closed(self):
        self.fails("table T\n\tmeasure M = ```\n\t\t\t1\n", 2, "never closed")

    def test_text_after_a_name(self):
        self.fails("table T\n\tcolumn Net Price\n", 2, "unexpected text")

    def test_a_line_that_is_not_tmdl(self):
        self.fails("table T\n\t= 3\n", 2, "cannot read")


if __name__ == "__main__":
    unittest.main()
