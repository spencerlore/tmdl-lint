import io
import json
import tempfile
import unittest
from pathlib import Path

from tmdl_lint.__main__ import find_definition, main

EXAMPLES = Path(__file__).parent.parent / "examples"
CLEAN, FAULTY = EXAMPLES / "clean", EXAMPLES / "faulty"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    code = main([str(a) for a in args], out, err)
    return code, out.getvalue(), err.getvalue()


class ExitCodes(unittest.TestCase):
    def test_clean_model(self):
        code, out, _ = run(CLEAN)
        self.assertEqual((code, out), (0, "nothing to report\n"))

    def test_errors_fail_the_run(self):
        code, out, _ = run(FAULTY)
        self.assertEqual(code, 1)
        self.assertIn("16 findings: 3 errors, 10 warnings, 3 notes", out)

    def test_warnings_alone_do_not(self):
        code, out, _ = run(FAULTY, "--disable", "relationship-both-directions,relationship-many-to-many,relationship-missing-column")
        self.assertEqual(code, 0)
        self.assertIn("13 findings: 10 warnings, 3 notes", out)

    def test_hiding_low_levels_does_not_hide_the_failure(self):
        code, out, _ = run(FAULTY, "--severity", "error")
        self.assertEqual(code, 1)
        self.assertEqual(len(out.strip().splitlines()), 5)

    def test_only(self):
        code, out, _ = run(FAULTY, "--only", "naming")
        self.assertEqual(code, 0)
        self.assertIn("Customer[cust_segment]", out)
        self.assertIn("1 finding: 1 note", out)

    def test_nothing_to_read(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, err = run(d)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no TMDL here", err)

    def test_unknown_rule(self):
        code, _, err = run(CLEAN, "--disable", "no-such-rule")
        self.assertEqual(code, 2)
        self.assertIn("no such rule: no-such-rule", err)

    def test_a_model_that_cannot_be_read_names_the_file_and_line(self):
        with tempfile.TemporaryDirectory() as d:
            tables = Path(d) / "tables"
            tables.mkdir()
            (tables / "Sales.tmdl").write_text("table Sales\n\tcolumn 'Net Price\n", encoding="utf-8")
            code, out, err = run(d)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "tmdl-lint: tables/Sales.tmdl:2: a name in single quotes is never closed\n")


class Finding(unittest.TestCase):
    def test_every_way_in_finds_the_same_folder(self):
        definition = CLEAN / "Shop.SemanticModel" / "definition"
        for start in (CLEAN, CLEAN / "Shop.SemanticModel", definition):
            self.assertEqual(find_definition(start), definition)

    def test_one_file_on_its_own(self):
        code, out, _ = run(FAULTY / "Shop.SemanticModel" / "definition" / "tables" / "Customer.tmdl", "--only", "naming")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Customer.tmdl:21: info: Customer[cust_segment]"))


class Formats(unittest.TestCase):
    def test_text(self):
        _, out, _ = run(FAULTY, "--only", "relationship-both-directions")
        self.assertEqual(out.splitlines()[0],
                         "relationships.tmdl:10: error: Sales[Store Key] -> Store[Store Key] filters in both directions, "
                         "which can make totals ambiguous and queries slow [relationship-both-directions]")

    def test_json(self):
        _, out, _ = run(FAULTY, "--format", "json")
        data = json.loads(out)
        self.assertEqual(data["summary"], {"error": 3, "warn": 10, "info": 3})
        self.assertEqual(set(data["findings"][0]), {"rule", "level", "object", "message", "file", "line"})

    def test_github(self):
        _, out, _ = run(FAULTY, "--format", "github", "--only", "relationship-inactive,measure-format,relationship-both-directions")
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("::error file="))
        self.assertIn("relationships.tmdl,line=10,title=relationship-both-directions::Sales[Store Key]", lines[0])
        self.assertTrue(lines[1].startswith("::notice file="))
        self.assertTrue(lines[2].startswith("::warning file="))
        self.assertIn("tables/Sales.tmdl,line=8,title=measure-format::", lines[2])

    def test_rules_lists_them_all(self):
        code, out, _ = run("rules")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 15)
        self.assertTrue(out.startswith("relationship-missing-column   error  "))


class Config(unittest.TestCase):
    def lint_with(self, toml, *args):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "tmdl-lint.toml"
            config.write_text(toml, encoding="utf-8")
            return run(FAULTY, "--config", config, *args)

    def test_disable_levels_and_ignore(self):
        code, out, _ = self.lint_with(
            'disable = ["relationship-missing-column", "measure-description"]\n'
            '[levels]\nrelationship-both-directions = "warn"\nnaming = "error"\n'
            '[ignore]\nrelationship-many-to-many = ["Sales[Customer Key] -> Customer[Customer Key]"]\nall = ["Old Targets"]\n')
        self.assertEqual(code, 1)   # naming is an error now
        self.assertIn("warn: Sales[Store Key] -> Store[Store Key]", out)
        self.assertIn("error: Customer[cust_segment]", out)
        for gone in ("relationship-missing-column", "measure-description", "many to many", "Old Targets"):
            self.assertNotIn(gone, out)

    def test_a_config_beside_the_model_is_picked_up(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tables").mkdir()
            (Path(d) / "tables" / "T.tmdl").write_text("table T\n\tmeasure M = 1\n", encoding="utf-8")
            self.assertIn("measure-format", run(d)[1])
            (Path(d) / "tmdl-lint.toml").write_text('disable = ["measure-format", "measure-description"]\n', encoding="utf-8")
            self.assertEqual(run(d)[1], "nothing to report\n")

    def test_a_config_that_names_no_real_rule_is_refused(self):
        code, _, err = self.lint_with('disable = ["measure-fromat"]\n')
        self.assertEqual(code, 2)
        self.assertIn("no such rule: measure-fromat", err)


if __name__ == "__main__":
    unittest.main()
