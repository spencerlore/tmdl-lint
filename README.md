# tmdl-lint

Checks a Power BI semantic model for the faults that make models slow, wrong or hard to use.
It reads the model as TMDL, the text format a Power BI project saves it in, so it can run on
a pull request and stop one before it merges.

I wrote the reader from Microsoft's published description of TMDL and tried it on models I
typed out by hand. I have not yet run it on a model saved by Power BI Desktop. If you do and
it trips over something, that is a bug I want to hear about.

## Use it

It needs Python 3.11 or newer and nothing else. From a copy of this repo:

```
pip install .
tmdl-lint path/to/project
```

Or skip the install and run `python -m tmdl_lint` from the repo folder.

The path can be the project folder, the `.SemanticModel` folder, the `definition` folder
inside it, or a single `.tmdl` file. There are two models under `examples/`: the same small
shop, once clean and once with faults planted in it.

```
$ tmdl-lint examples/faulty
relationships.tmdl:5: error: Sales[Customer Key] -> Customer[Customer Key] is many to many; put a table with one row per key between the two [relationship-many-to-many]
relationships.tmdl:10: error: Sales[Store Key] -> Store[Store Key] filters in both directions, which can make totals ambiguous and queries slow [relationship-both-directions]
relationships.tmdl:15: warn: model has no table marked as a date table, but Sales[Order Date] joins on a date; mark one so time intelligence works [date-table]
relationships.tmdl:19: info: Sales[Ship Date] -> Date[Date] is inactive and only applies inside USERELATIONSHIP [relationship-inactive]
relationships.tmdl:24: error: Sales[Promotion Key] -> Promotion[Promotion Key] points at Sales[Promotion Key] and Promotion[Promotion Key], which are not in the model [relationship-missing-column]
tables/Customer.tmdl:21: info: Customer[cust_segment] still looks like a source name; give it a name people would say [naming]
tables/Old Targets.tmdl:1: warn: Old Targets is not related to anything and nothing refers to it [table-orphan]
tables/Sales.tmdl:8: warn: Sales[Total Quantity] has no description for people browsing the model [measure-description]
tables/Sales.tmdl:8: warn: Sales[Total Quantity] has no format string, so visuals show the raw number [measure-format]
tables/Sales.tmdl:11: warn: Sales[Revenue] has the same expression as Sales[Sales Amount] [duplicate-measure-expression]
tables/Sales.tmdl:29: warn: Sales[Product Key] is a key used to join tables and is not hidden [key-column-visible]
tables/Sales.tmdl:52: warn: Sales[Net Price] is a floating point number; decimal keeps money exact [float-type]
tables/Sales.tmdl:66: warn: Sales[Load Batch] is hidden and nothing refers to it; remove it to save memory [column-unused]
tables/Sales.tmdl:72: info: Sales[Line Total] is calculated at refresh and stored in the model; a measure or the source query is usually cheaper [calculated-column]
tables/Sales.tmdl:72: warn: Sales[Line Total] is a floating point number; decimal keeps money exact [float-type]
tables/Store.tmdl:21: warn: Store[Store Number] is a number that should never be added up; set summarizeBy to none [numeric-default-summary]

16 findings: 3 errors, 10 warnings, 3 notes
```

Each line is the file and line, the level, the thing it is about, what is wrong, and the rule.

The exit code is 1 if there is any error, 0 if there are only warnings and notes, and 2 if
the model could not be read. A model that cannot be read says where:

```
tmdl-lint: tables/Sales.tmdl:2: a name in single quotes is never closed
```

Options:

- `--format json` for a machine, `--format github` for annotations on a pull request
- `--disable rule,rule` switches rules off, `--only rule,rule` runs just those
- `--severity warn` or `--severity error` leaves the lower levels out of the output
- `--config file` reads settings from a file other than `tmdl-lint.toml`

In a GitHub workflow, once it is installed, one step is enough:

```yaml
- run: tmdl-lint . --format github
```

## The rules

`tmdl-lint rules` prints this list.

| Rule | Level | Why |
| --- | --- | --- |
| `relationship-missing-column` | error | A relationship that points at a table or column that is not there does nothing. |
| `relationship-many-to-many` | error | A many-to-many join spreads filters in ways that are hard to reason about; a table with one row per key in between is clearer. |
| `relationship-both-directions` | error | A two-way filter can make totals ambiguous and slows queries down. |
| `relationship-inactive` | info | An inactive relationship only applies inside USERELATIONSHIP, which is easy to forget. |
| `measure-format` | warn | A measure with no format string shows the raw number in every visual. |
| `measure-description` | warn | A description is what people see when they hover over a measure in the field list. |
| `duplicate-measure-expression` | warn | Two measures with the same expression will drift apart when one is changed. |
| `key-column-visible` | warn | Join keys in the field list get dragged into visuals instead of the dimension's own columns. |
| `column-unused` | warn | A hidden column that nothing refers to still takes memory and refresh time. |
| `numeric-default-summary` | warn | Codes, numbers and years get summed by default when dropped into a visual. |
| `float-type` | warn | Floating point rounds money; a decimal column keeps it exact. |
| `date-table` | warn | Time intelligence functions need a table marked as the date table. |
| `table-orphan` | warn | A table with no relationship and no references is not part of the model. |
| `calculated-column` | info | A calculated column is worked out at refresh and stored; a measure or the source query is usually cheaper. |
| `naming` | info | Names are what people read in the field list, so they should be words and not source column names. |

The errors are the three things I would stop a pull request for. The rest is advice. If you
see it differently, change the levels.

## Settings

Put a `tmdl-lint.toml` beside the model or up to three folders above it:

```toml
disable = ["measure-description"]

[levels]
relationship-both-directions = "warn"
naming = "error"

[ignore]
column-unused = ["Sales[Load Batch]"]   # one column or measure
all = ["Old Targets"]                   # everything in a table
```

To quiet one object where it is declared, put the rule in its description, or in an annotation:

```
/// tmdl-lint: ignore relationship-both-directions
relationship sales-store
	fromColumn: Sales.'Store Key'
	toColumn: Store.'Store Key'
	crossFilteringBehavior: bothDirections
```

```
	measure Scratch = 1
		annotation tmdl-lint-ignore = measure-format, measure-description
```

On a table, either one covers everything inside it.

## How it works

`parser.py` reads TMDL into a tree. It goes by indentation, a tab or a run of spaces per
level, and knows the few shapes the language has: an object (`table Sales`), a property
(`dataType: int64`), a true-or-false property written as a bare word (`isHidden`), an
expression after `=` on the same line, on the lines below or between triple backticks, and
`///` descriptions. It keeps the file and line of every object.

`model.py` turns the tree into tables, columns, measures and relationships, and reads the DAX
far enough to know which columns it mentions. It does not understand DAX. It strips strings
and comments and looks for `Table[Column]` and `[Column]`.

`rules.py` is the list above. A rule is a few lines that look at the model and yield what
they find, so adding one is short.

A relationship with one bad end still counts for the end that exists. That way one mistake
is reported once, and not again as an unused column and a table with no relationships.

## Limits

- Not yet run on files saved by Power BI Desktop, as said at the top.
- It reads tables, relationships, roles and the model file. Cultures and perspectives are
  skipped, and nothing looks inside report files.
- The key and money rules go by names: `Product Key`, `CustomerID`, `Net Price`. A key called
  `Ref` will not be noticed, and a column called `Sales Rep` in floating point will be.
- "Unused" means nothing in the model refers to it. It cannot tell you that a visible column
  is on no report.
- A measure reached only through a calculation group or a field parameter is not followed.

## Tests

```
python -m unittest discover -s tests
```

## License

MIT
