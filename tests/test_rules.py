import unittest
from pathlib import Path

from tmdl_lint import RULES, Model, lint, parse
from tmdl_lint.__main__ import read_model
from tmdl_lint.model import split_ref

EXAMPLES = Path(__file__).parent.parent / "examples"

# A small model with nothing wrong with it. Each test breaks one thing.
GOOD = """
table Sales

	/// Units sold.
	measure Units = SUM(Sales[Quantity])
		formatString: #,0

	column 'Product Key'
		dataType: int64
		isHidden
		sourceColumn: ProductKey
		summarizeBy: none

	column 'Order Date'
		dataType: dateTime
		isHidden
		sourceColumn: OrderDate

	column Quantity
		dataType: int64
		isHidden
		sourceColumn: Quantity

table Product

	column 'Product Key'
		dataType: int64
		isHidden
		isKey
		sourceColumn: ProductKey

	column Product
		dataType: string
		sourceColumn: ProductName

table Date
	dataCategory: Time

	column Date
		dataType: dateTime
		isKey
		sourceColumn: Date

relationship sales-product
	fromColumn: Sales.'Product Key'
	toColumn: Product.'Product Key'

relationship sales-date
	fromColumn: Sales.'Order Date'
	toColumn: Date.Date
"""


def run(text, config=None):
    return lint(Model(parse(text)), config)


def rules(text, config=None):
    return [f.rule for f in run(text, config)]


def broken(old, new):
    assert old in GOOD, old
    return GOOD.replace(old, new, 1)


class TheGoodModel(unittest.TestCase):
    def test_is_quiet(self):
        self.assertEqual(run(GOOD), [])

    def test_clean_example_is_quiet(self):
        model, _ = read_model(EXAMPLES / "clean" / "Shop.SemanticModel" / "definition")
        self.assertEqual(lint(model), [])

    def test_faulty_example_trips_every_rule(self):
        model, _ = read_model(EXAMPLES / "faulty" / "Shop.SemanticModel" / "definition")
        self.assertEqual({f.rule for f in lint(model)}, {rule for rule, _, _ in RULES})


class EachRule(unittest.TestCase):
    def only(self, text, rule, obj=None, level=None):
        found = run(text)
        self.assertEqual([f.rule for f in found], [rule], found)
        if obj:
            self.assertEqual(found[0].object, obj)
        if level:
            self.assertEqual(found[0].level, level)
        return found[0]

    def test_measure_format(self):
        self.only(broken("\t\tformatString: #,0\n", ""), "measure-format", "Sales[Units]", "warn")

    def test_a_dynamic_format_string_counts(self):
        self.assertEqual(run(broken("\t\tformatString: #,0\n", '\t\tformatStringDefinition = "0"\n')), [])

    def test_measure_description(self):
        f = self.only(broken("\t/// Units sold.\n", ""), "measure-description", "Sales[Units]")
        self.assertEqual(f.line, 4)

    def test_hidden_measures_need_no_description(self):
        self.assertEqual(run(broken("\t/// Units sold.\n\tmeasure Units = SUM(Sales[Quantity])\n", "\tmeasure Units = SUM(Sales[Quantity])\n\t\tisHidden\n")), [])

    def test_duplicate_measure_expression(self):
        text = broken("\tcolumn 'Product Key'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsourceColumn: ProductKey\n\t\tsummarizeBy: none\n",
                      "\t/// Units again.\n\tmeasure Pieces =\n\t\t\tSUM( Sales[Quantity] )\n\t\tformatString: #,0\n\n"
                      "\tcolumn 'Product Key'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsourceColumn: ProductKey\n\t\tsummarizeBy: none\n")
        f = self.only(text, "duplicate-measure-expression", "Sales[Pieces]")
        self.assertIn("Sales[Units]", f.message)

    def test_both_directions(self):
        self.only(broken("\ttoColumn: Product.'Product Key'\n", "\ttoColumn: Product.'Product Key'\n\tcrossFilteringBehavior: bothDirections\n"),
                  "relationship-both-directions", "Sales[Product Key] -> Product[Product Key]", "error")

    def test_many_to_many(self):
        self.only(broken("\ttoColumn: Product.'Product Key'\n", "\ttoColumn: Product.'Product Key'\n\ttoCardinality: many\n"),
                  "relationship-many-to-many", level="error")

    def test_one_to_one_is_fine(self):
        self.assertEqual(run(broken("\ttoColumn: Product.'Product Key'\n", "\ttoColumn: Product.'Product Key'\n\tfromCardinality: one\n")), [])

    def test_inactive(self):
        self.only(broken("\ttoColumn: Date.Date\n", "\ttoColumn: Date.Date\n\tisActive: false\n"), "relationship-inactive", level="info")

    def test_missing_column(self):
        f = self.only(broken("\ttoColumn: Product.'Product Key'\n", "\ttoColumn: Product.'Product Code'\n"), "relationship-missing-column", level="error")
        self.assertIn("Product[Product Code]", f.message)

    def test_missing_table_and_unset_end(self):
        text = GOOD + "\nrelationship nowhere\n\tfromColumn: Sales.Quantity\n"
        f = self.only(text, "relationship-missing-column")
        self.assertIn("toColumn is not set", f.message)

    def test_key_column_visible_on_the_fact_side(self):
        self.only(broken("\tcolumn 'Product Key'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsourceColumn: ProductKey\n\t\tsummarizeBy: none\n",
                         "\tcolumn 'Product Key'\n\t\tdataType: int64\n\t\tsourceColumn: ProductKey\n\t\tsummarizeBy: none\n"),
                  "key-column-visible", "Sales[Product Key]")

    def test_key_column_visible_on_the_dimension_side(self):
        self.only(broken("\t\tisHidden\n\t\tisKey\n", "\t\tisKey\n"), "key-column-visible", "Product[Product Key]")

    def test_a_date_people_pick_from_may_stay_visible(self):
        self.assertNotIn("key-column-visible", rules(GOOD))   # Date[Date] is a key, and visible

    def test_column_unused(self):
        text = broken("\tcolumn Quantity\n", "\tcolumn 'Load Batch'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsourceColumn: LoadBatch\n\n\tcolumn Quantity\n")
        self.only(text, "column-unused", "Sales[Load Batch]")

    def test_columns_count_as_used_through_dax_sort_and_hierarchy(self):
        text = GOOD.replace("table Date\n\tdataCategory: Time\n", "table Date\n\tdataCategory: Time\n\n"
                            "\tcolumn Month\n\t\tdataType: string\n\t\tsortByColumn: 'Month Number'\n\n"
                            "\tcolumn 'Month Number'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsummarizeBy: none\n\n"
                            "\tcolumn 'Week Start'\n\t\tdataType: dateTime\n\t\tisHidden\n\n"
                            "\tcolumn Flag\n\t\tdataType: boolean\n\t\tisHidden\n\n"
                            "\tcolumn Workday = IF([Flag], \"Yes\", \"No\")\n\t\tdataType: string\n\n"
                            "\thierarchy Weeks\n\t\tlevel Week\n\t\t\tcolumn: 'Week Start'\n")
        self.assertEqual(run(text), [])

    def test_a_name_inside_a_dax_string_or_comment_does_not_count(self):
        text = broken("\tcolumn Quantity\n", "\tcolumn Note\n\t\tdataType: string\n\t\tisHidden\n\n\tcolumn Quantity\n")
        text = text.replace("SUM(Sales[Quantity])", 'SUM(Sales[Quantity]) + LEN("Sales[Note]") // Sales[Note]')
        self.assertEqual(rules(text), ["column-unused"])

    def test_numeric_default_summary(self):
        text = broken("\tcolumn Product\n", "\tcolumn 'Model Year'\n\t\tdataType: int64\n\t\tsourceColumn: ModelYear\n\n\tcolumn Product\n")
        self.only(text, "numeric-default-summary", "Product[Model Year]")
        self.assertEqual(run(text.replace("sourceColumn: ModelYear\n", "sourceColumn: ModelYear\n\t\tsummarizeBy: none\n")), [])

    def test_float_type(self):
        text = broken("\tcolumn Quantity\n", "\tcolumn 'Net Price'\n\t\tdataType: double\n\t\tisHidden\n\n\tcolumn Quantity\n")
        text = text.replace("SUM(Sales[Quantity])", "SUMX(Sales, Sales[Quantity] * Sales[Net Price])")
        self.only(text, "float-type", "Sales[Net Price]")
        self.assertEqual(run(text.replace("dataType: double", "dataType: decimal")), [])

    def test_calculated_column(self):
        text = broken("\tcolumn Quantity\n", "\tcolumn Doubled = Sales[Quantity] * 2\n\t\tdataType: int64\n\n\tcolumn Quantity\n")
        self.only(text, "calculated-column", "Sales[Doubled]", "info")

    def test_date_table(self):
        f = self.only(broken("table Date\n\tdataCategory: Time\n", "table Date\n"), "date-table", "model")
        self.assertIn("Sales[Order Date]", f.message)

    def test_table_orphan(self):
        self.only(GOOD + "\ntable 'Old Targets'\n\n\tcolumn Region\n\t\tdataType: string\n", "table-orphan", "Old Targets")

    def test_a_table_that_dax_mentions_is_not_an_orphan(self):
        text = (GOOD + "\ntable Rates\n\n\tcolumn Rate\n\t\tdataType: decimal\n").replace("SUM(Sales[Quantity])", "SUM(Sales[Quantity]) * MAX(Rates[Rate])")
        self.assertEqual(run(text), [])

    def test_naming(self):
        self.only(broken("\tcolumn Product\n", "\tcolumn prod_name\n"), "naming", "Product[prod_name]", "info")
        self.only(broken("\tcolumn Product\n", "\tcolumn ' Product'\n"), "naming", "Product[ Product]")


class Quieting(unittest.TestCase):
    TWO_WAY = broken("\ttoColumn: Product.'Product Key'\n", "\ttoColumn: Product.'Product Key'\n\tcrossFilteringBehavior: bothDirections\n")

    def test_disable(self):
        self.assertEqual(run(self.TWO_WAY, {"disable": ["relationship-both-directions"]}), [])

    def test_change_a_level(self):
        self.assertEqual(run(self.TWO_WAY, {"levels": {"relationship-both-directions": "warn"}})[0].level, "warn")

    def test_ignore_an_object_or_a_whole_table(self):
        text = broken("\t\tformatString: #,0\n", "")
        self.assertEqual(run(text, {"ignore": {"measure-format": ["Sales[Units]"]}}), [])
        self.assertEqual(run(text, {"ignore": {"all": ["sales"]}}), [])
        self.assertEqual(rules(text, {"ignore": {"measure-format": ["Product"]}}), ["measure-format"])

    def test_a_description_line_quiets_one_object(self):
        text = self.TWO_WAY.replace("relationship sales-product", "/// tmdl-lint: ignore relationship-both-directions\nrelationship sales-product")
        self.assertEqual(run(text), [])

    def test_the_ignore_line_is_not_a_description(self):
        text = broken("\t/// Units sold.\n", "\t/// tmdl-lint: ignore measure-format\n")
        self.assertEqual(rules(text), ["measure-description"])

    def test_an_annotation_quiets_too_and_a_table_covers_what_is_in_it(self):
        text = broken("\t\tformatString: #,0\n", "\t\tannotation tmdl-lint-ignore = measure-format\n")
        self.assertEqual(run(text), [])
        text = broken("\t\tformatString: #,0\n", "").replace("table Sales\n", "/// tmdl-lint: ignore measure-format, naming\ntable Sales\n")
        self.assertEqual(run(text), [])


class Details(unittest.TestCase):
    def test_references(self):
        self.assertEqual(split_ref("Sales.'Product Key'"), ("Sales", "Product Key"))
        self.assertEqual(split_ref("'Old ''Targets'''.Region"), ("Old 'Targets'", "Region"))
        self.assertIsNone(split_ref("Sales"))

    def test_names_match_in_any_case(self):
        self.assertEqual(run(GOOD.replace("fromColumn: Sales.'Product Key'", "fromColumn: SALES.'product key'")), [])

    def test_a_table_declared_in_two_parts_is_one_table(self):
        self.assertEqual(run(GOOD + "\ntable Sales\n\n\t/// More units.\n\tmeasure 'Units Doubled' = [Units] * 2\n\t\tformatString: #,0\n"), [])

    def test_findings_come_in_file_and_line_order(self):
        found = run(broken("\t\tformatString: #,0\n", "") + "\ntable Loose\n\n\tcolumn X\n\t\tdataType: string\n")
        self.assertEqual([f.line for f in found], sorted(f.line for f in found))


if __name__ == "__main__":
    unittest.main()
