# grocy-cli

A zero-dependency CLI for [Grocy](https://grocy.info/) — the self-hosted grocery/household ERP. Written in Python using only the standard library (`urllib.request` + `json`). No pip install required.

## Features

- **Stock management** — add, consume, transfer, inventory, and list stock
- **Product CRUD** — create, list, show, delete products with locations and quantity units
- **Recipe import** — import recipes from any URL with schema.org JSON-LD markup, including automatic ingredient parsing and product matching
- **Recipe management** — list, show, add recipes; check fulfillment; consume; add missing to shopping list
- **Meal planning** — manage meal plan entries and sections
- **Shopping list** — add, remove, clear, add missing/expired products
- **Tasks & chores** — list, add, complete, and undo
- **Calendar** — export Grocy calendar as iCal
- **Bulk add** — pipe CSV to quickly add multiple products at once
- **JSON output** — `--json` flag on any command for machine-readable output

## Requirements

- Python 3.9+
- A running Grocy instance (self-hosted or demo at `https://grocy.info`)

## Setup

### 1. Download

```bash
curl -O https://raw.githubusercontent.com/zarguell/grocy-cli/main/grocy.py
chmod +x grocy.py
```

Or clone the repo:

```bash
git clone https://github.com/zarguell/grocy-cli.git
```

### 2. Configure

Create `~/.grocy.env` with your Grocy credentials:

```
GROCY_BASE_URL=https://your-grocy-instance.com
GROCY_KEY=your-api-key-here
```

Alternatively, set environment variables directly:

```bash
export GROCY_BASE_URL=https://your-grocy-instance.com
export GROCY_KEY=your-api-key-here
```

To use a different env file location:

```bash
export GROCY_ENV_FILE=/path/to/custom.env
```

### 3. Run

```bash
./grocy.py stock
```

## Usage

### Stock

```bash
grocy.py stock                    # List current stock
grocy.py stock volatile           # Due soon, expired, missing
grocy.py stock show <id>          # Show product stock details
grocy.py stock add <id> --amount N [--price X] [--best-before-date YYYY-MM-DD]
grocy.py stock consume <id> --amount N [--spoiled] [--recipe-id N]
grocy.py stock inventory <id> --amount N    # Set exact stock level
grocy.py stock transfer <id> --amount N --to-location <id>
```

### Products

```bash
grocy.py product list
grocy.py product add --name NAME --location-id N [--qu-id-purchase N] [--qu-id-stock N] [--min-stock N]
grocy.py product show <id>
grocy.py product delete <id>
grocy.py product lookup-barcode <barcode>
```

### Locations, Quantity Units, Groups

```bash
grocy.py location list
grocy.py location add --name NAME

grocy.py qu list

grocy.py group list
grocy.py group add --name NAME
```

### Shopping List

```bash
grocy.py shopping list [--list-id N]
grocy.py shopping add <product_id> --amount N [--list-id N]
grocy.py shopping remove <product_id> --amount N [--list-id N]
grocy.py shopping clear [--list-id N]
grocy.py shopping add-missing [--list-id N]
grocy.py shopping add-expired [--list-id N]
```

### Recipes

```bash
grocy.py recipe list
grocy.py recipe show <id>
grocy.py recipe add --name NAME [--servings N] [--description "HTML"]
grocy.py recipe ingredients <id>
grocy.py recipe fulfillment <id>          # Check if you have enough stock
grocy.py recipe fulfillment-all           # Check all recipes
grocy.py recipe consume <id>              # Consume ingredients
grocy.py recipe shopping <id>             # Add missing to shopping list
grocy.py recipe import <url-or-file> [--dry-run]  # Import from schema.org JSON-LD
```

#### Recipe Import

The `recipe import` command fetches a recipe URL, extracts schema.org `Recipe` JSON-LD, parses ingredients via regex (handles unicode fractions, ranges, parenthetical notes), fuzzy-matches to existing products, and auto-creates missing ones.

```bash
# Preview without importing
grocy.py recipe import https://example.com/pasta-recipe --dry-run

# Import for real
grocy.py recipe import https://example.com/pasta-recipe
```

### Meal Plan

```bash
grocy.py mealplan list
grocy.py mealplan add --recipe-id N --day YYYY-MM-DD [--section-id N] [--servings N]
grocy.py mealplan sections
```

### Tasks & Chores

```bash
grocy.py task list
grocy.py task add --name NAME [--due YYYY-MM-DD] [--assigned-to N]
grocy.py task complete <id>
grocy.py task undo <id>

grocy.py chore list
grocy.py chore execute <id>
```

### Calendar

```bash
grocy.py calendar ical    # Raw iCal output (pipe to file)
```

### Bulk Add

Pipe CSV or use `--file` to add multiple products at once:

```bash
echo "Bananas, 5, Countertop, 7, piece" | grocy.py bulk-add
grocy.py bulk-add --file groceries.csv
```

Format: `Name, Amount, Location, BestBeforeDays[, QU]`

Auto-creates missing products and quantity units. Idempotent on re-run.

### Global Flags

```bash
--json    # Force raw JSON output on any command
```

## API Gotchas Reference

These are the non-obvious Grocy API behaviors that this CLI handles for you:

| Issue | Details |
|-------|---------|
| **PUT is minimal** | Send only `id` + changed fields. Read-only fields cause HTTP 400. |
| **Stock inventory uses `new_amount`** | Not `amount`. Sets stock to exactly N. |
| **Product creation returns `created_object_id`** | Not `id`. |
| **Stock add returns a list** | Not a dict — don't call `.get()` on it. |
| **Recipe `base_servings` ignored on POST** | Must PUT after creation to set both `base_servings` and `desired_servings`. |
| **Recipe description is HTML** | Not markdown. Uses a WYSIWYG editor. |
| **Product names are unique** | Can't rename to match another product. |
| **QU conversions required** | Recipe positions with different QU from stock QU need a `quantity_unit_conversion` first. |

## License

MIT
