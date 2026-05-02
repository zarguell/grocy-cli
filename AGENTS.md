# Grocy CLI — Agent Instructions

This file contains instructions for AI agents (CLAUDE.md-style) working with the Grocy CLI tool (`grocy.py`) and the Grocy REST API.

## Setup

- **CLI location:** `./grocy.py` (stdlib-only Python, no pip install)
- **Config:** `~/.grocy.env` with `GROCY_KEY` and `GROCY_BASE_URL`, or env vars
- **Auth:** `GROCY-API-KEY` header on every API request
- **OpenAPI spec:** Available from your Grocy instance at `/api/openapi/specification`

```bash
# Quick stock check
./grocy.py stock
./grocy.py stock volatile          # due soon, expired, missing

# Products
./grocy.py product list
./grocy.py product add --name NAME --location-id N --qu-id-stock QU

# Recipes
./grocy.py recipe list
./grocy.py recipe import <url> --dry-run    # ALWAYS dry-run first
./grocy.py recipe fulfillment <id>          # check stock coverage
```

## Critical API Gotchas

These will bite you if you don't know them. Read carefully.

### Best Before Dates
- Set `default_best_before_days` on products — Grocy auto-calculates dates on stock add when omitted
- Products with `default_best_before_days=0` stamp today's date — always set this
- Existing stock entry dates can be fixed via `PUT /stock/entry/{id}` (set `best_before_date`)

### PUT Requires Minimal Fields
- `PUT /objects/products/{id}` — send only `id`, `name`, and the fields you're changing
- Do NOT send `row_created_timestamp` or other read-only fields (HTTP 400)

### Stock Inventory
- `POST /stock/products/{id}/inventory` — body field is `new_amount` (NOT `amount`)
- Sets stock to exactly the given amount

### Stock Add Response
- Returns a **list** (not a dict) — don't call `.get()` on the response

### Product Creation Response
- POST to `/objects/products` returns `{"created_object_id": "N"}` — NOT `{"id": N}`
- Use `result.get("id") or int(result.get("created_object_id", 0))` to handle both

### Stock Quantity Units (CRITICAL)
- Products have `qu_id_stock` — the unit for inventory tracking
- **Always set `qu_id_stock` correctly at creation time**
- Changing it later on a product with stock requires a `quantity_unit_conversion` first
- Fulfillment checks use `recipes_pos_resolved` which converts recipe QU to stock QU — fake 1:1 conversions cause wildly wrong fulfillment numbers

### Product Names Are UNIQUE
- Cannot rename to match another existing name (HTTP 500: `UNIQUE constraint failed`)
- To fix ingredient mismatches: update `recipes_pos` entries, then delete orphan product

### Recipe Description is HTML (NOT Markdown)
- Grocy uses a WYSIWYG editor — expects HTML: `<p>`, `<b>`, `<ul><li>`, `<ol><li>`, `<h3>`, etc.
- **⚠️ PUT replaces the entire description** — it does NOT append. Read first, merge, then PUT.
- The CLI's `_md_to_html()` converts markdown to these tags

### Recipe Servings
- POST ignores `base_servings` and `desired_servings` (sets both to 1)
- Must PUT after creation: `{"id": N, "base_servings": N, "desired_servings": N}`

### QU Conversions for Recipe Positions
- If recipe QU (`qu_id`) differs from product stock QU, create a `quantity_unit_conversion` first or POST returns HTTP 400
- `POST /objects/quantity_unit_conversions` with `product_id: null` creates a **global** conversion for all products

## Recipe Import Workflow

1. **Always `--dry-run` first** to verify ingredient matching
2. If dry-run shows wrong fuzzy matches (e.g. "heavy cream" → "Cashew Cream"), pre-create the correct product via `product add` before importing. Exact match wins over fuzzy.
3. Auto-created products often need name cleanup (parenthetical notes, modifiers) — fix with PUT
4. Auto-created 1:1 unit conversions are placeholders — review in UI (1 oz ≠ 1 piece)
5. Use `--dry-run` as a planning tool: it shows matched, unmatched, and unparseable ingredients

## Ingredient Parser

Handles: unicode fractions (½, ⅓), ranges ("4-5" → average), parenthetical notes, "juice of X" patterns, unit normalization (tbsp→Tablespoon, tsp→Teaspoon, etc.)

Skip words detected in cleaned text: "to taste", "as needed", "optional", "for garnish", etc.

## Parent/Child Products

Products can have `parent_product_id` — child products roll up stock to the parent for fulfillment:
- Recipe references the **parent** product
- Grocy checks combined child stock for fulfillment and auto-consumes from children
- Use for: oils (brands), spices (package sizes), breads, pasta types
- Not for: fundamentally different ingredients (fennel seeds vs fennel bulb)

## Product Pricing

- Set per-transaction: `POST /stock/products/{id}/add {"amount": N, "price": 3.49}`
- `current_price` from `GET /stock/products/{id}` — NOT from the product object (that `last_price` is unreliable)
- Recipe cost = stored_amount × price_per_stock_unit (after unit conversion)
- **Inventorying to 0 removes stock entries** which can break price calculations

## Python Pattern (for direct API calls)

When you need to go beyond the CLI:

```python
import urllib.request, json, os

def grocy_api(method, path, data=None):
    base = os.environ.get('GROCY_BASE_URL', '')
    key = os.environ.get('GROCY_KEY', '')
    url = f"{base.rstrip('/')}/api{path}"
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header('GROCY-API-KEY', key)
    if data:
        req.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else None
```

## Entities via Generic CRUD

Full CRUD: `GET/POST/PUT/DELETE /objects/{entity}` for:
`products`, `chores`, `product_barcodes`, `locations`, `quantity_units`, `quantity_unit_conversions`, `shopping_list`, `shopping_lists`, `recipes`, `recipes_pos`, `recipes_nestings`, `tasks`, `task_categories`, `product_groups`, `equipment`, `userfields`

Read-only views: `stock`, `stock_log`, `stock_current_locations`, `chores_log`, `meal_plan`, `meal_plan_sections`, `recipes_pos_resolved`, `quantity_unit_conversions_resolved`
