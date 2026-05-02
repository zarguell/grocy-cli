#!/usr/bin/env python3
"""Grocy CLI tool — stdlib only, no third-party dependencies."""

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import date, timedelta
from fractions import Fraction
import re


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_ENV_FILE = os.path.join(os.path.expanduser("~"), ".grocy.env")
DEFAULT_BASE_URL = "https://grocy.example.com/"


def load_env_file(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    env = {}
    with open(path, "r") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    return env


def get_config() -> tuple:
    env_file = load_env_file(os.environ.get("GROCY_ENV_FILE", DEFAULT_ENV_FILE))
    base_url = (
        os.environ.get("GROCY_BASE_URL")
        or env_file.get("GROCY_BASE_URL")
        or DEFAULT_BASE_URL
    )
    api_key = os.environ.get("GROCY_KEY") or env_file.get("GROCY_KEY", "")
    base_url = base_url.rstrip("/")
    if base_url.endswith("/api"):
        base_url = base_url[:-4]
    return base_url, api_key


# ---------------------------------------------------------------------------
# API helper
# ---------------------------------------------------------------------------


def api_request(method: str, path: str, data: dict | None = None, raise_on_error: bool = False):
    base_url, api_key = get_config()
    url = f"{base_url}/api{path}"
    headers = {"GROCY-API-KEY": api_key}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            if not raw:
                return None
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw)
            msg = err.get("error_message") or err.get("error") or raw
        except (json.JSONDecodeError, AttributeError):
            msg = raw or exc.reason
        if raise_on_error:
            raise
        print(f"HTTP {exc.code}: {msg}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        if raise_on_error:
            raise
        print(f"Connection error: {exc.reason}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _print_table(data: list, columns: list | None = None) -> None:
    if not data:
        print("(empty)")
        return
    if columns is None:
        columns = list(data[0].keys())
    col_widths = {}
    for col in columns:
        col_widths[col] = max(
            len(str(col)),
            max((len(str(row.get(col, ""))) for row in data), default=0),
        )
    header = "  ".join(str(col).ljust(col_widths[col]) for col in columns)
    print(header)
    print("  ".join("-" * col_widths[col] for col in columns))
    for row in data:
        print("  ".join(str(row.get(col, "")).ljust(col_widths[col]) for col in columns))


def print_result(result, force_json=False, columns=None):
    if force_json:
        print(json.dumps(result, indent=2))
        return
    if isinstance(result, list) and (len(result) == 0 or isinstance(result[0], dict)):
        _print_table(result, columns=columns)
    else:
        print(json.dumps(result, indent=2))


# ---------------------------------------------------------------------------
# Ingredient parser (schema.org → Grocy)
# ---------------------------------------------------------------------------

UNICODE_FRACTIONS = {
    '½': Fraction(1, 2), '⅓': Fraction(1, 3), '⅔': Fraction(2, 3),
    '¼': Fraction(1, 4), '¾': Fraction(3, 4), '⅕': Fraction(1, 5),
    '⅖': Fraction(2, 5), '⅗': Fraction(3, 5), '⅛': Fraction(1, 8),
    '⅜': Fraction(3, 8), '⅝': Fraction(5, 8), '⅞': Fraction(7, 8),
}

UNIT_MAP = {
    'tbsp': 'Tablespoon', 'tbs': 'Tablespoon', 'tablespoon': 'Tablespoon',
    'tablespoons': 'Tablespoon',
    'tsp': 'Teaspoon', 'teaspoon': 'Teaspoon', 'teaspoons': 'Teaspoon',
    'cup': 'Cup', 'cups': 'Cup',
    'oz': 'Ounce', 'ounce': 'Ounce', 'ounces': 'Ounce',
    'lb': 'Pound', 'lb.': 'Pound', 'pound': 'Pound', 'pounds': 'Pound',
    'piece': 'Piece', 'pieces': 'Piece',
    'can': 'Can', 'cans': 'Can',
    'jar': 'Jar', 'jars': 'Jar',
    'bottle': 'Bottle', 'bottles': 'Bottle',
    'bag': 'Bag', 'bags': 'Bag',
    'bunch': 'Bunch', 'bunches': 'Bunch',
    'box': 'Box', 'boxes': 'Box',
    'loaf': 'Loaf', 'loaves': 'Loaf',
    'dozen': 'Dozen',
    'liter': 'Liter', 'liters': 'Liter', 'litre': 'Liter', 'litres': 'Liter',
    'gallon': 'Gallon', 'gallons': 'Gallon',
    'pack': 'Pack', 'packs': 'Pack',
    'roll': 'Roll', 'rolls': 'Roll',
    # Vague units → Piece
    'clove': 'Piece', 'cloves': 'Piece',
    'head': 'Piece', 'heads': 'Piece',
    'stalk': 'Piece', 'stalks': 'Piece',
    'sprig': 'Piece', 'sprigs': 'Piece',
    'stick': 'Piece', 'sticks': 'Piece',
    'slice': 'Piece', 'slices': 'Piece',
    'whole': 'Piece',
    'pinch': 'Teaspoon', 'dash': 'Teaspoon',
}

# Words that look like units but are size adjectives — skip them
SKIP_WORDS = {'large', 'medium', 'small', 'extra', 'fresh', 'dried', 'frozen',
              'canned', 'organic', 'ripe', 'thin', 'thick', 'fine', 'coarse'}


def _parse_amount(s):
    """Parse amount string to float. Handles '2 1/2', '½', '0.5', '4-5' (avg)."""
    s = s.strip()
    # Handle ranges like "4-5" → average 4.5
    range_m = re.match(r'^([\d/.]+)\s*[-–—]\s*([\d/.]+)$', s)
    if range_m:
        lo = _parse_single_amount(range_m.group(1))
        hi = _parse_single_amount(range_m.group(2))
        return (lo + hi) / 2
    return _parse_single_amount(s)


def _parse_single_amount(s):
    """Parse a single amount (no ranges)."""
    result = Fraction(0)
    for part in s.split():
        if part in UNICODE_FRACTIONS:
            result += UNICODE_FRACTIONS[part]
        elif '/' in part:
            result += Fraction(part)
        else:
            try:
                result += Fraction(part)
            except (ValueError, ZeroDivisionError):
                pass
    return float(result)


def _normalize_qu(unit_str):
    """Map unit string to canonical Grocy QU name, or None."""
    return UNIT_MAP.get(unit_str.strip().lower().rstrip('.'))


def _clean_product_name(name):
    """Strip trailing prep phrases, states, and modifiers from product name."""
    MODIFIERS = (
        r'drained|rinsed|chopped|minced|diced|sliced|grated|shredded'
        r'|crushed|ground|peeled|deveined|boneless|skinless|packed'
        r'|thinly sliced|finely chopped|coarsely chopped'
        r'|at room temp(?:erature)?|room temperature|melted|softened'
        r'|divided|optional|or more|to taste|as needed|for garnish'
        r'|for serving|for frying|for sautéing'
    )
    original = name
    name = re.sub(r',?\s*(?:' + MODIFIERS + r').*$', '', name, flags=re.IGNORECASE)
    name = name.strip().rstrip(',').strip()
    # If stripping ate the whole name, keep the original modifier — it's
    # part of the product name (e.g. "ground black pepper", "fresh basil")
    return name if name else original


def parse_ingredient(text):
    """Parse ingredient string → {name, amount, qu, note, parseable} or None."""
    text = text.strip()
    if not text:
        return None

    # Remove parenthetical notes
    notes_match = re.search(r'\(([^)]+)\)', text)
    notes = notes_match.group(1) if notes_match else None
    cleaned = re.sub(r'\([^)]*\)', '', text).strip()

    # Skip obviously unparseable (check cleaned text, not original —
    # parenthetical notes like "(more or less to taste)" shouldn't trigger skip)
    lower = cleaned.lower()
    skip = ['to taste', 'as needed', 'optional', 'for garnish', 'for serving',
            'for frying', 'for sautéing', 'salt and pepper', 'and serve',
            'on the side']
    if any(w in lower for w in skip):
        return {'name': text, 'amount': None, 'qu': None, 'note': notes, 'parseable': False}

    # Pattern: {amount} {unit} {name}
    m = re.match(r'^([½⅓⅔¼¾⅕⅖⅗⅛⅜⅝⅞\d\s/\.\-–—]+)\s+(.+)$', cleaned)
    if m:
        try:
            amount = _parse_amount(m.group(1))
        except (ValueError, ZeroDivisionError):
            return {'name': text, 'amount': None, 'qu': None, 'note': notes, 'parseable': False}
        if amount <= 0:
            return {'name': text, 'amount': None, 'qu': None, 'note': notes, 'parseable': False}

        rest = m.group(2).strip()
        words = rest.split()
        qu_name = None
        name_start = 0

        # Try first 1-2 words as unit
        for i in range(min(2, len(words))):
            candidate = ' '.join(words[:i + 1]).lower()
            mapped = _normalize_qu(candidate)
            if mapped and candidate not in SKIP_WORDS:
                qu_name = mapped
                name_start = i + 1
                break

        product_name = _clean_product_name(' '.join(words[name_start:]))
        if not product_name:
            return {'name': text, 'amount': None, 'qu': None, 'note': notes, 'parseable': False}

        return {
            'name': product_name,
            'amount': amount,
            'qu': qu_name or 'Piece',
            'note': notes,
            'parseable': True,
        }

    # Pattern: "juice/zest of 1 lemon"
    m = re.match(r'^(juice|zest|pulp|rind)\s+of\s+(.+)$', lower)
    if m:
        inner = parse_ingredient(m.group(2).strip())
        if inner and inner['parseable']:
            inner['name'] = f"{m.group(1)} of {inner['name']}"
            return inner

    return {'name': text, 'amount': None, 'qu': None, 'note': notes, 'parseable': False}


# ---------------------------------------------------------------------------
# Schema.org JSON-LD extractor
# ---------------------------------------------------------------------------


def extract_schema_recipes(html):
    """Extract Recipe objects from HTML containing JSON-LD."""
    recipes = []
    for match in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE,
    ):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            _walk_find_recipes(item, recipes)
    return recipes


def _walk_find_recipes(obj, out):
    """Recursively collect objects with @type Recipe."""
    if isinstance(obj, dict):
        types = obj.get('@type', [])
        if isinstance(types, str):
            types = [types]
        if 'Recipe' in types:
            out.append(obj)
            return  # don't recurse into the recipe itself
        for v in obj.values():
            _walk_find_recipes(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_find_recipes(item, out)


# ---------------------------------------------------------------------------
# Product fuzzy matcher
# ---------------------------------------------------------------------------


def match_product(name, products):
    """Match parsed ingredient name to existing Grocy product. Returns (product, match_type)."""
    name_lower = name.lower().strip()
    name_tokens = set(re.findall(r'\w+', name_lower))

    # Exact
    for p in products:
        if p['name'].lower() == name_lower:
            return p, 'exact'

    # Substring containment
    for p in products:
        pn = p['name'].lower()
        if name_lower in pn or pn in name_lower:
            return p, 'fuzzy'

    # Token overlap ≥50%
    for p in products:
        p_tokens = set(re.findall(r'\w+', p['name'].lower()))
        overlap = name_tokens & p_tokens
        if overlap and len(overlap) >= max(len(name_tokens), len(p_tokens)) * 0.5:
            return p, 'fuzzy'

    return None, None


# ---------------------------------------------------------------------------
# Subcommand handlers — Bulk Add
# ---------------------------------------------------------------------------


def _resolve_location_id(name: str) -> int:
    """Resolve location name (case-insensitive) to ID. Raises on not found."""
    locations = api_request("GET", "/objects/locations")
    for loc in locations:
        if loc["name"].lower() == name.strip().lower():
            return loc["id"]
    available = ", ".join(f'{l["name"]}={l["id"]}' for l in locations)
    print(f"Unknown location '{name}'. Available: {available}", file=sys.stderr)
    sys.exit(1)


def _resolve_qu_id(name: str) -> int:
    """Resolve quantity unit name (case-insensitive) to ID, auto-create if missing."""
    qus = api_request("GET", "/objects/quantity_units")
    for qu in qus:
        if qu["name"].lower() == name.strip().lower():
            return qu["id"]
    # Auto-create
    result = api_request("POST", "/objects/quantity_units", data={"name": name.strip()})
    qu_id = result["id"]
    print(f"  Created quantity unit: {name} (id={qu_id})")
    return qu_id


def _qu_name(qu_id: int) -> str:
    """Return quantity unit name for a given ID."""
    qus = api_request("GET", "/objects/quantity_units")
    for qu in qus:
        if qu["id"] == qu_id:
            return qu["name"]
    return str(qu_id)


def _find_product_by_name(name: str):
    """Return product dict or None."""
    products = api_request("GET", "/objects/products")
    for p in products:
        if p["name"].lower() == name.strip().lower():
            return p
    return None


def _ensure_product(name: str, location_id: int, qu_id: int, bbd_days: int) -> int:
    """Create product if missing, set default_best_before_days. Return product ID."""
    existing = _find_product_by_name(name)
    if existing:
        pid = existing["id"]
        # Update BBD if product has it set to 0 or if it differs
        current_bbd = existing.get("default_best_before_days", 0)
        if bbd_days > 0 and current_bbd != bbd_days:
            api_request("PUT", f"/objects/products/{pid}", data={
                "id": pid, "name": name,
                "default_best_before_days": bbd_days,
            })
        return pid
    body = {
        "name": name,
        "location_id": location_id,
        "qu_id_purchase": qu_id,
        "qu_id_stock": qu_id,
        "default_best_before_days": bbd_days,
    }
    result = api_request("POST", "/objects/products", data=body)
    return result.get("id") or int(result.get("created_object_id", 0))


def cmd_bulk_add(args):
    """Bulk-add products from CSV input. Format: Name, Amount, Location, BestBeforeDays, QU"""
    # Read lines from file or stdin
    if args.file:
        with open(args.file, "r") as fh:
            lines = fh.readlines()
    elif not sys.stdin.isatty():
        lines = sys.stdin.read().splitlines()
    else:
        print("Provide input via --file or pipe to stdin.", file=sys.stderr)
        print("Format: Name, Amount, Location, BestBeforeDays, QU", file=sys.stderr)
        print("  QU defaults to 'Piece' if omitted", file=sys.stderr)
        print("Example: Bananas, 5, Countertop, 7, piece", file=sys.stderr)
        sys.exit(1)

    created = 0
    skipped = 0
    errors = 0

    for lineno, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            print(f"Line {lineno}: need at least Name, Amount, Location, BestBeforeDays — got: {line}", file=sys.stderr)
            errors += 1
            continue

        name = parts[0]
        try:
            amount = float(parts[1])
        except ValueError:
            print(f"Line {lineno}: invalid amount '{parts[1]}'", file=sys.stderr)
            errors += 1
            continue

        location_name = parts[2]
        try:
            bbd_days = int(parts[3])
        except ValueError:
            print(f"Line {lineno}: invalid best_before_days '{parts[3]}'", file=sys.stderr)
            errors += 1
            continue

        qu_name = parts[4] if len(parts) > 4 else "Piece"

        try:
            location_id = _resolve_location_id(location_name)
            qu_id = _resolve_qu_id(qu_name)
            product_id = _ensure_product(name, location_id, qu_id, bbd_days)
            api_request("POST", f"/stock/products/{product_id}/add", data={"amount": amount})
            print(f"  + {name} x{amount:g} {qu_name} → {location_name}")
            created += 1
        except SystemExit:
            errors += 1
        except Exception as exc:
            print(f"Line {lineno} ({name}): {exc}", file=sys.stderr)
            errors += 1

    print(f"\nDone: {created} added, {errors} errors")


# ---------------------------------------------------------------------------
# Subcommand handlers — Stock
# ---------------------------------------------------------------------------


def cmd_stock(args):
    result = api_request("GET", "/stock")
    print_result(result, force_json=args.json)


def cmd_stock_volatile(args):
    result = api_request("GET", "/stock/volatile")
    print_result(result, force_json=args.json)


def cmd_stock_show(args):
    result = api_request("GET", f"/stock/products/{args.product_id}")
    print_result(result, force_json=args.json)


def cmd_stock_add(args):
    body = {"amount": args.amount}
    if args.price is not None:
        body["price"] = args.price
    if args.best_before_date:
        body["best_before_date"] = args.best_before_date
    if args.location_id is not None:
        body["location_id"] = args.location_id
    result = api_request("POST", f"/stock/products/{args.product_id}/add", data=body)
    print_result(result, force_json=args.json)


def cmd_stock_consume(args):
    body = {"amount": args.amount}
    if args.spoiled:
        body["spoiled"] = True
    if args.recipe_id is not None:
        body["recipe_id"] = args.recipe_id
    result = api_request("POST", f"/stock/products/{args.product_id}/consume", data=body)
    print_result(result, force_json=args.json)


def cmd_stock_inventory(args):
    body = {"new_amount": args.amount}
    result = api_request("POST", f"/stock/products/{args.product_id}/inventory", data=body)
    print_result(result, force_json=args.json)


def cmd_stock_transfer(args):
    body = {"amount": args.amount, "location_id": args.to_location}
    result = api_request("POST", f"/stock/products/{args.product_id}/transfer", data=body)
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Product
# ---------------------------------------------------------------------------


def cmd_product_list(args):
    result = api_request("GET", "/objects/products")
    print_result(result, force_json=args.json, columns=["id", "name", "product_group_id", "location_id"])


def cmd_product_add(args):
    body = {"name": args.name, "location_id": args.location_id}
    if args.qu_id_purchase is not None:
        body["qu_id_purchase"] = args.qu_id_purchase
    if args.qu_id_stock is not None:
        body["qu_id_stock"] = args.qu_id_stock
    if args.min_stock is not None:
        body["min_stock_amount"] = args.min_stock
    if args.description:
        body["description"] = args.description
    result = api_request("POST", "/objects/products", data=body)
    print_result(result, force_json=args.json)


def cmd_product_show(args):
    result = api_request("GET", f"/objects/products/{args.id}")
    print_result(result, force_json=args.json)


def cmd_product_delete(args):
    result = api_request("DELETE", f"/objects/products/{args.id}")
    print_result(result, force_json=args.json)


def cmd_product_lookup_barcode(args):
    result = api_request("GET", f"/stock/products/by-barcode/{args.barcode}")
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Location
# ---------------------------------------------------------------------------


def cmd_location_list(args):
    result = api_request("GET", "/objects/locations")
    print_result(result, force_json=args.json, columns=["id", "name"])


def cmd_location_add(args):
    body = {"name": args.name}
    if args.description:
        body["description"] = args.description
    result = api_request("POST", "/objects/locations", data=body)
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Quantity Units
# ---------------------------------------------------------------------------


def cmd_qu_list(args):
    result = api_request("GET", "/objects/quantity_units")
    print_result(result, force_json=args.json, columns=["id", "name", "description"])


# ---------------------------------------------------------------------------
# Subcommand handlers — Product Groups
# ---------------------------------------------------------------------------


def cmd_group_list(args):
    result = api_request("GET", "/objects/product_groups")
    print_result(result, force_json=args.json, columns=["id", "name"])


def cmd_group_add(args):
    body = {"name": args.name}
    result = api_request("POST", "/objects/product_groups", data=body)
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Shopping List
# ---------------------------------------------------------------------------


def cmd_shopping_list(args):
    result = api_request("GET", "/objects/shopping_list")
    if args.list_id is not None:
        result = [r for r in result if r.get("list_id") == args.list_id]
    print_result(result, force_json=args.json, columns=["id", "product_id", "amount", "list_id"])


def cmd_shopping_add(args):
    body = {"product_id": args.product_id, "amount": args.amount}
    if args.list_id is not None:
        body["list_id"] = args.list_id
    result = api_request("POST", "/stock/shoppinglist/add-product", data=body)
    print_result(result, force_json=args.json)


def cmd_shopping_remove(args):
    body = {"product_id": args.product_id, "amount": args.amount}
    if args.list_id is not None:
        body["list_id"] = args.list_id
    result = api_request("POST", "/stock/shoppinglist/remove-product", data=body)
    print_result(result, force_json=args.json)


def cmd_shopping_clear(args):
    body = {}
    if args.list_id is not None:
        body["list_id"] = args.list_id
    result = api_request("POST", "/stock/shoppinglist/clear", data=body)
    print_result(result, force_json=args.json)


def cmd_shopping_add_missing(args):
    body = {}
    if args.list_id is not None:
        body["list_id"] = args.list_id
    result = api_request("POST", "/stock/shoppinglist/add-missing-products", data=body)
    print_result(result, force_json=args.json)


def cmd_shopping_add_expired(args):
    body = {}
    if args.list_id is not None:
        body["list_id"] = args.list_id
    result = api_request("POST", "/stock/shoppinglist/add-expired-products", data=body)
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Recipe
# ---------------------------------------------------------------------------


def cmd_recipe_list(args):
    result = api_request("GET", "/objects/recipes")
    print_result(result, force_json=args.json, columns=["id", "name", "servings"])


def cmd_recipe_show(args):
    result = api_request("GET", f"/objects/recipes/{args.id}")
    print_result(result, force_json=args.json)


def cmd_recipe_add(args):
    body = {"name": args.name}
    if args.description:
        body["description"] = args.description
    if args.servings is not None:
        body["desired_servings"] = args.servings
    result = api_request("POST", "/objects/recipes", data=body)
    print_result(result, force_json=args.json)


def cmd_recipe_ingredients(args):
    result = api_request("GET", "/objects/recipes_pos")
    if isinstance(result, list):
        result = [r for r in result if r.get("recipe_id") == args.id]
    print_result(result, force_json=args.json, columns=["id", "recipe_id", "product_id", "amount"])


def cmd_recipe_fulfillment(args):
    result = api_request("GET", f"/recipes/{args.id}/fulfillment")
    print_result(result, force_json=args.json)


def cmd_recipe_fulfillment_all(args):
    result = api_request("GET", "/recipes/fulfillment")
    print_result(result, force_json=args.json)


def cmd_recipe_consume(args):
    result = api_request("POST", f"/recipes/{args.id}/consume")
    print_result(result, force_json=args.json)


def cmd_recipe_shopping(args):
    result = api_request("POST", f"/recipes/{args.id}/add-not-fulfilled-products-to-shoppinglist")
    print_result(result, force_json=args.json)


def _md_to_html(text):
    """Convert minimal markdown to Grocy WYSIWYG-compatible HTML.

    Grocy's WYSIWYG editor preserves: <p>, <b>, <u>, <i>, <ul><li>,
    <ol><li>, <h3>, <br />, <table>, <a>. Use these for rich formatting.
    """
    import re
    out = []
    lines = text.split("\n")

    # Accumulate consecutive items of the same type
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()

        # ## heading → <h3>
        m = re.match(r'^#{1,3}\s+(.+)$', stripped)
        if m:
            out.append(f"<h3>{_inline_fmt(m.group(1))}</h3>")
            i += 1
            continue

        # Numbered list: "N. Text" or "Step N — Text"
        m = re.match(r'^(?:Step\s+)?(\d+)\s*[.)—]\s*(.+)$', stripped)
        if m:
            items = []
            while i < len(lines):
                s = lines[i].strip()
                sm = re.match(r'^(?:Step\s+)?(\d+)\s*[.)—]\s*(.+)$', s)
                if sm:
                    items.append(sm.group(2))
                    i += 1
                elif s == "":
                    i += 1  # skip blank between list items
                else:
                    break
            out.append("<ol>" + "".join(f"<li>{_inline_fmt(t)}</li>" for t in items) + "</ol>")
            continue

        # Unordered list: "- Text" or "* Text"
        m = re.match(r'^[-*]\s+(.+)$', stripped)
        if m:
            items = []
            while i < len(lines):
                s = lines[i].strip()
                sm = re.match(r'^[-*]\s+(.+)$', s)
                if sm:
                    items.append(sm.group(1))
                    i += 1
                elif s == "":
                    i += 1
                else:
                    break
            out.append("<ul>" + "".join(f"<li>{_inline_fmt(t)}</li>" for t in items) + "</ul>")
            continue

        # Blank line → skip (paragraph separation handled below)
        if not stripped:
            i += 1
            continue

        # Plain paragraph — accumulate consecutive non-blank non-list lines
        para_lines = []
        while i < len(lines):
            s = lines[i].strip()
            if not s:
                i += 1
                break
            # Stop if we hit a heading or list
            if re.match(r'^#{1,3}\s+', s) or re.match(r'^(?:Step\s+)?\d+\s*[.)—]', s) or re.match(r'^[-*]\s+', s):
                break
            para_lines.append(s)
            i += 1
        if para_lines:
            out.append(f"<p>{_inline_fmt(' '.join(para_lines))}</p>")

    return "\n".join(out)


def _inline_fmt(text):
    """Convert inline markdown to HTML: **bold**, *italic*, [link](url)."""
    import re
    # Bold: **text** → <b>text</b>
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    # Italic: *text* → <i>text</i> (but not inside bold tags)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', text)
    # Links: [text](url) → <a href="url">text</a>
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', text)
    return text


def _flatten_instructions(items, _number=True):
    """Flatten schema.org recipeInstructions into markdown text.

    Handles:
      - ["Step 1 text", "Step 2 text"]  (flat strings)
      - [{"@type": "HowToStep", "text": "..."}]
      - [{"@type": "HowToSection", "name": "...", "itemListElement": [...]}]

    When _number=True (default, outermost call), auto-numbers steps.
    Recursive calls pass _number=False to avoid double numbering.
    """
    parts = []
    for item in items:
        if isinstance(item, str):
            parts.append(re.sub(r'^Step\s+\d+[.:)]\s*', '', item.strip()))
        elif isinstance(item, dict):
            atype = item.get("@type", "")
            if atype == "HowToSection":
                section_name = item.get("name", "")
                if section_name:
                    parts.append(f"## {section_name}")
                sub = item.get("itemListElement", [])
                if sub:
                    parts.append(_flatten_instructions(sub, _number=False))
            elif atype == "HowToStep":
                text = item.get("text", "")
                if text:
                    parts.append(re.sub(r'^Step\s+\d+[.:)]\s*', '', text.strip()))
            elif "text" in item:
                parts.append(re.sub(r'^Step\s+\d+[.:)]\s*', '', item["text"].strip()))
            else:
                # Fallback: stringify the dict
                text = item.get("name", str(item))
                if text:
                    parts.append(re.sub(r'^Step\s+\d+[.:)]\s*', '', str(text).strip()))

    if not _number:
        return "\n\n".join(p for p in parts if p)

    # Auto-number plain text steps (non-heading, non-section entries)
    # First expand any sub-sections that were joined above
    expanded = []
    for part in parts:
        if "\n\n" in part and not part.startswith("## "):
            expanded.extend(part.split("\n\n"))
        else:
            expanded.append(part)

    step_num = 0
    numbered = []
    for part in expanded:
        if part.startswith("## "):
            step_num = 0  # reset per section
            numbered.append(part)
        else:
            step_num += 1
            numbered.append(f"Step {step_num} — {part}")
    return "\n\n".join(numbered)


def cmd_recipe_import(args):
    """Import a recipe from a URL or schema.org JSON file."""
    source = args.source
    dry_run = args.dry_run

    # 1. Load recipe JSON
    if source.startswith("http://") or source.startswith("https://"):
        print(f"Fetching {source} ...", file=sys.stderr)
        req = urllib.request.Request(source, headers={
            "User-Agent": "Mozilla/5.0 (compatible; GrocyCLI/1.0)",
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            print(f"HTTP {exc.code}: {exc.reason}", file=sys.stderr)
            sys.exit(1)
        except urllib.error.URLError as exc:
            print(f"Connection error: {exc.reason}", file=sys.stderr)
            sys.exit(1)

        recipes = extract_schema_recipes(html)
        if not recipes:
            print("No schema.org Recipe found in page.", file=sys.stderr)
            sys.exit(1)
        recipe = recipes[0]
    elif os.path.isfile(source):
        with open(source, "r") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            recipe = data[0]
        else:
            recipe = data
    else:
        print(f"Not a URL or file: {source}", file=sys.stderr)
        sys.exit(1)

    # 2. Extract recipe fields
    name = recipe.get("name", "Unnamed Recipe")
    servings = 1
    if recipe.get("recipeYield"):
        yield_str = str(recipe["recipeYield"])
        m = re.search(r'(\d+)', yield_str)
        if m:
            servings = int(m.group(1))
    instructions = recipe.get("recipeInstructions", "")
    if isinstance(instructions, list):
        instructions = _flatten_instructions(instructions)

    # 3. Parse ingredients
    raw_ingredients = recipe.get("recipeIngredient", [])
    if isinstance(raw_ingredients, str):
        raw_ingredients = [raw_ingredients]

    parsed = []
    unparseable = []
    for ing in raw_ingredients:
        result = parse_ingredient(str(ing))
        if result is None:
            continue
        if result["parseable"]:
            parsed.append(result)
        else:
            unparseable.append(result["name"])

    if not parsed:
        print("No parseable ingredients found.", file=sys.stderr)
        sys.exit(1)

    # 4. Match products (existing) or prepare for auto-creation
    products = api_request("GET", "/objects/products")
    matched = []
    unmatched = []
    for ing in parsed:
        product, match_type = match_product(ing["name"], products)
        if product:
            matched.append({**ing, "product": product, "match_type": match_type})
        else:
            unmatched.append(ing)

    # 5. Report
    print(f"\nRecipe: {name}", file=sys.stderr)
    print(f"Servings: {servings}", file=sys.stderr)
    print(f"\n--- Matched ingredients ({len(matched)}) ---", file=sys.stderr)
    for ing in matched:
        tag = ""
        if ing["match_type"] == "fuzzy":
            tag = f"  [fuzzy: '{ing['name']}' → '{ing['product']['name']}']"
        print(f"  {ing['product']['name']}: {ing['amount']} {ing['qu']}{tag}", file=sys.stderr)

    if unmatched:
        print(f"\n--- New products to create ({len(unmatched)}) ---", file=sys.stderr)
        for ing in unmatched:
            qu_id = _resolve_qu_id(ing["qu"])
            qu_name = _qu_name(qu_id)
            print(f"  + {ing['name']}: {ing['amount']} {qu_name}", file=sys.stderr)

    if unparseable:
        print(f"\n--- Skipped (unparseable, {len(unparseable)}) ---", file=sys.stderr)
        for u in unparseable:
            print(f"  {u}", file=sys.stderr)

    if dry_run:
        print("\n(dry run — nothing imported)", file=sys.stderr)
        return

    # 6. Create recipe
    recipe_body = {"name": name, "base_servings": servings, "desired_servings": servings}
    if instructions:
        html = _md_to_html(instructions[:2000])  # Grocy renders description as HTML
        if source.startswith("http"):
            html += f"\n<p><a href=\"{source}\">Source</a></p>"
        recipe_body["description"] = html
    recipe_result = api_request("POST", "/objects/recipes", data=recipe_body)
    recipe_id = recipe_result.get("id") or int(recipe_result.get("created_object_id", 0))
    print(f"\nCreated recipe '{name}' (id={recipe_id})", file=sys.stderr)

    # Grocy ignores base_servings and desired_servings on POST — set via PUT
    api_request("PUT", f"/objects/recipes/{recipe_id}", data={
        "id": recipe_id,
        "base_servings": servings,
        "desired_servings": servings,
    })

    # 7. Auto-create products for unmatched ingredients
    #    Sets the parsed QU as the product's stock QU so recipe fulfillment
    #    works correctly without needing unit conversions.
    auto_created = []
    for ing in unmatched:
        qu_id = _resolve_qu_id(ing["qu"])
        pid = _ensure_product(ing["name"], location_id=2, qu_id=qu_id, bbd_days=30)
        # Refresh product list once to pick up newly created products
        products = api_request("GET", "/objects/products")
        product = next((p for p in products if p["id"] == pid), None)
        if product:
            matched.append({**ing, "product": product, "match_type": "created"})
            auto_created.append(ing["name"])
    unmatched = []  # All are now resolved

    if auto_created:
        print(f"\nAuto-created {len(auto_created)} products: {', '.join(auto_created)}", file=sys.stderr)

    # 8. Create ingredient positions
    #    If the parsed QU doesn't match the product's stock QU and no
    #    unit conversion exists, create a 1:1 conversion as a placeholder
    #    so Grocy doesn't reject it and the right unit label is shown.
    pos_count = 0
    qu_fixes = []
    for ing in matched:
        qu_id = _resolve_qu_id(ing["qu"])
        product = ing["product"]
        default_qu = product.get("qu_id_stock")

        if qu_id != default_qu:
            # Try the parsed QU — if 400 (no conversion), create one
            try:
                api_request("POST", "/objects/recipes_pos", data={
                    "recipe_id": recipe_id,
                    "product_id": product["id"],
                    "amount": ing["amount"],
                    "qu_id": qu_id,
                }, raise_on_error=True)
            except urllib.error.HTTPError as exc:
                if exc.code == 400:
                    # Create a 1:1 unit conversion as placeholder
                    api_request("POST", "/objects/quantity_unit_conversions", data={
                        "product_id": product["id"],
                        "from_qu_id": qu_id,
                        "to_qu_id": default_qu,
                        "factor": 1.0,
                    })
                    qu_fixes.append(f"  {product['name']}: 1 {ing['qu']} = 1 {_qu_name(default_qu)} (auto-created, review needed)")
                    # Retry now that conversion exists
                    api_request("POST", "/objects/recipes_pos", data={
                        "recipe_id": recipe_id,
                        "product_id": product["id"],
                        "amount": ing["amount"],
                        "qu_id": qu_id,
                    })
                else:
                    raise
        else:
            api_request("POST", "/objects/recipes_pos", data={
                "recipe_id": recipe_id,
                "product_id": product["id"],
                "amount": ing["amount"],
                "qu_id": qu_id,
            })
        pos_count += 1

    if qu_fixes:
        print(f"\n--- Auto-created unit conversions (review in UI!) ---", file=sys.stderr)
        for f in qu_fixes:
            print(f, file=sys.stderr)

    print(f"Added {pos_count} ingredient positions.", file=sys.stderr)
    print(f"✓ Recipe ready — use `grocy.py recipe consume {recipe_id}` after cooking.", file=sys.stderr)


# ---------------------------------------------------------------------------
# Subcommand handlers — Meal Plan
# ---------------------------------------------------------------------------


def cmd_mealplan_list(args):
    result = api_request("GET", "/objects/meal_plan")
    print_result(result, force_json=args.json, columns=["id", "recipe_id", "day", "section_id"])


def cmd_mealplan_add(args):
    body = {"recipe_id": args.recipe_id, "day": args.day}
    if args.section_id is not None:
        body["section_id"] = args.section_id
    if args.servings is not None:
        body["recipe_servings"] = args.servings
    result = api_request("POST", "/objects/meal_plan", data=body)
    print_result(result, force_json=args.json)


def cmd_mealplan_sections(args):
    result = api_request("GET", "/objects/meal_plan_sections")
    print_result(result, force_json=args.json, columns=["id", "name"])


# ---------------------------------------------------------------------------
# Subcommand handlers — Tasks
# ---------------------------------------------------------------------------


def cmd_task_list(args):
    result = api_request("GET", "/objects/tasks")
    print_result(result, force_json=args.json, columns=["id", "name", "due_date", "assigned_to_user_id", "completed"])


def cmd_task_add(args):
    body = {"name": args.name}
    if args.due:
        body["due_date"] = args.due
    if args.assigned_to is not None:
        body["assigned_to_user_id"] = args.assigned_to
    if args.category_id is not None:
        body["category_id"] = args.category_id
    result = api_request("POST", "/objects/tasks", data=body)
    print_result(result, force_json=args.json)


def cmd_task_complete(args):
    result = api_request("POST", f"/tasks/{args.id}/complete")
    print_result(result, force_json=args.json)


def cmd_task_undo(args):
    result = api_request("POST", f"/tasks/{args.id}/undo")
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Chores
# ---------------------------------------------------------------------------


def cmd_chore_list(args):
    result = api_request("GET", "/objects/chores")
    print_result(result, force_json=args.json, columns=["id", "name", "next_execution"])


def cmd_chore_execute(args):
    result = api_request("POST", f"/chores/{args.id}/execute")
    print_result(result, force_json=args.json)


# ---------------------------------------------------------------------------
# Subcommand handlers — Calendar
# ---------------------------------------------------------------------------


def cmd_calendar_ical(args):
    base_url, api_key = get_config()
    url = f"{base_url}/api/calendar/ical"
    req = urllib.request.Request(url, headers={"GROCY-API-KEY": api_key}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            sys.stdout.buffer.write(resp.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw)
            msg = err.get("error_message") or err.get("error") or raw
        except (json.JSONDecodeError, AttributeError):
            msg = raw or exc.reason
        print(f"HTTP {exc.code}: {msg}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"Connection error: {exc.reason}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# Argparse setup
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grocy.py",
        description="Grocy ERP CLI tool",
    )
    parser.add_argument(
        "--json", dest="json", action="store_true", default=False,
        help="Force JSON output for any command",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # -- Bulk Add -------------------------------------------------------------
    p = sub.add_parser("bulk-add", help="Bulk-add products from CSV (pipe or --file)")
    p.add_argument("--file", default=None, help="CSV file path (default: stdin)")
    p.set_defaults(func=cmd_bulk_add)

    # -- Stock ----------------------------------------------------------------
    sp_stock = sub.add_parser("stock", help="Stock management")
    sp_stock_sub = sp_stock.add_subparsers(dest="subcommand")
    sp_stock.set_defaults(func=cmd_stock)  # default to list when no subcommand

    sp_stock_sub.add_parser("list", help="List current stock").set_defaults(func=cmd_stock)
    sp_stock_sub.add_parser("volatile", help="Show volatile stock").set_defaults(func=cmd_stock_volatile)

    p = sp_stock_sub.add_parser("add", help="Add stock")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--price", type=float, default=None)
    p.add_argument("--best-before-date", default=None)
    p.add_argument("--location-id", type=int, default=None)
    p.set_defaults(func=cmd_stock_add)

    p = sp_stock_sub.add_parser("consume", help="Consume stock")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--spoiled", action="store_true", default=False)
    p.add_argument("--recipe-id", type=int, default=None)
    p.set_defaults(func=cmd_stock_consume)

    p = sp_stock_sub.add_parser("inventory", help="Set inventory level")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.set_defaults(func=cmd_stock_inventory)

    p = sp_stock_sub.add_parser("transfer", help="Transfer stock")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--to-location", type=int, required=True, dest="to_location")
    p.set_defaults(func=cmd_stock_transfer)

    p = sp_stock_sub.add_parser("show", help="Show product stock")
    p.add_argument("product_id")
    p.set_defaults(func=cmd_stock_show)

    # -- Product --------------------------------------------------------------
    sp_product = sub.add_parser("product", help="Product management")
    sp_product_sub = sp_product.add_subparsers(dest="subcommand", required=True)

    sp_product_sub.add_parser("list", help="List products").set_defaults(func=cmd_product_list)

    p = sp_product_sub.add_parser("add", help="Add a product")
    p.add_argument("--name", required=True)
    p.add_argument("--location-id", type=int, required=True, dest="location_id")
    p.add_argument("--qu-id-purchase", type=int, default=None, dest="qu_id_purchase")
    p.add_argument("--qu-id-stock", type=int, default=None, dest="qu_id_stock")
    p.add_argument("--min-stock", type=int, default=None, dest="min_stock")
    p.add_argument("--description", default=None)
    p.set_defaults(func=cmd_product_add)

    p = sp_product_sub.add_parser("show", help="Show a product")
    p.add_argument("id")
    p.set_defaults(func=cmd_product_show)

    p = sp_product_sub.add_parser("delete", help="Delete a product")
    p.add_argument("id")
    p.set_defaults(func=cmd_product_delete)

    p = sp_product_sub.add_parser("lookup-barcode", help="Lookup by barcode")
    p.add_argument("barcode")
    p.set_defaults(func=cmd_product_lookup_barcode)

    # -- Location -------------------------------------------------------------
    sp_location = sub.add_parser("location", help="Location management")
    sp_location_sub = sp_location.add_subparsers(dest="subcommand", required=True)

    sp_location_sub.add_parser("list", help="List locations").set_defaults(func=cmd_location_list)

    p = sp_location_sub.add_parser("add", help="Add a location")
    p.add_argument("--name", required=True)
    p.add_argument("--description", default=None)
    p.set_defaults(func=cmd_location_add)

    # -- Quantity Units -------------------------------------------------------
    sp_qu = sub.add_parser("qu", help="Quantity units")
    sp_qu_sub = sp_qu.add_subparsers(dest="subcommand", required=True)

    sp_qu_sub.add_parser("list", help="List quantity units").set_defaults(func=cmd_qu_list)

    # -- Product Groups -------------------------------------------------------
    sp_group = sub.add_parser("group", help="Product groups")
    sp_group_sub = sp_group.add_subparsers(dest="subcommand", required=True)

    sp_group_sub.add_parser("list", help="List product groups").set_defaults(func=cmd_group_list)

    p = sp_group_sub.add_parser("add", help="Add a product group")
    p.add_argument("--name", required=True)
    p.set_defaults(func=cmd_group_add)

    # -- Shopping List --------------------------------------------------------
    sp_shopping = sub.add_parser("shopping", help="Shopping list")
    sp_shopping_sub = sp_shopping.add_subparsers(dest="subcommand", required=True)

    p = sp_shopping_sub.add_parser("list", help="List shopping items")
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_list)

    p = sp_shopping_sub.add_parser("add", help="Add product to shopping list")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_add)

    p = sp_shopping_sub.add_parser("remove", help="Remove from shopping list")
    p.add_argument("product_id", type=int)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_remove)

    p = sp_shopping_sub.add_parser("clear", help="Clear shopping list")
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_clear)

    p = sp_shopping_sub.add_parser("add-missing", help="Add missing products")
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_add_missing)

    p = sp_shopping_sub.add_parser("add-expired", help="Add expired products")
    p.add_argument("--list-id", type=int, default=None, dest="list_id")
    p.set_defaults(func=cmd_shopping_add_expired)

    # -- Recipe ---------------------------------------------------------------
    sp_recipe = sub.add_parser("recipe", help="Recipe management")
    sp_recipe_sub = sp_recipe.add_subparsers(dest="subcommand", required=True)

    sp_recipe_sub.add_parser("list", help="List recipes").set_defaults(func=cmd_recipe_list)

    p = sp_recipe_sub.add_parser("show", help="Show a recipe")
    p.add_argument("id")
    p.set_defaults(func=cmd_recipe_show)

    p = sp_recipe_sub.add_parser("add", help="Add a recipe")
    p.add_argument("--name", required=True)
    p.add_argument("--description", default=None)
    p.add_argument("--servings", type=int, default=None)
    p.set_defaults(func=cmd_recipe_add)

    p = sp_recipe_sub.add_parser("ingredients", help="Show recipe ingredients")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_recipe_ingredients)

    p = sp_recipe_sub.add_parser("fulfillment", help="Recipe fulfillment")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_recipe_fulfillment)

    sp_recipe_sub.add_parser("fulfillment-all", help="All recipes fulfillment").set_defaults(func=cmd_recipe_fulfillment_all)

    p = sp_recipe_sub.add_parser("consume", help="Consume a recipe")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_recipe_consume)

    p = sp_recipe_sub.add_parser("shopping", help="Add unfulfilled to shopping list")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_recipe_shopping)

    p = sp_recipe_sub.add_parser("import", help="Import recipe from URL or schema.org JSON file")
    p.add_argument("source", help="Recipe URL or path to schema.org JSON-LD file")
    p.add_argument("--dry-run", action="store_true", dest="dry_run",
                    help="Show what would be imported without creating anything")
    p.set_defaults(func=cmd_recipe_import)

    # -- Meal Plan ------------------------------------------------------------
    sp_mealplan = sub.add_parser("mealplan", help="Meal plan")
    sp_mealplan_sub = sp_mealplan.add_subparsers(dest="subcommand", required=True)

    sp_mealplan_sub.add_parser("list", help="List meal plan entries").set_defaults(func=cmd_mealplan_list)

    p = sp_mealplan_sub.add_parser("add", help="Add meal plan entry")
    p.add_argument("--recipe-id", type=int, required=True, dest="recipe_id")
    p.add_argument("--day", required=True)
    p.add_argument("--section-id", type=int, default=None, dest="section_id")
    p.add_argument("--servings", type=int, default=None, dest="servings")
    p.set_defaults(func=cmd_mealplan_add)

    sp_mealplan_sub.add_parser("sections", help="List meal plan sections").set_defaults(func=cmd_mealplan_sections)

    # -- Task -----------------------------------------------------------------
    sp_task = sub.add_parser("task", help="Task management")
    sp_task_sub = sp_task.add_subparsers(dest="subcommand", required=True)

    sp_task_sub.add_parser("list", help="List tasks").set_defaults(func=cmd_task_list)

    p = sp_task_sub.add_parser("add", help="Add a task")
    p.add_argument("--name", required=True)
    p.add_argument("--due", default=None)
    p.add_argument("--assigned-to", type=int, default=None, dest="assigned_to")
    p.add_argument("--category-id", type=int, default=None, dest="category_id")
    p.set_defaults(func=cmd_task_add)

    p = sp_task_sub.add_parser("complete", help="Mark task complete")
    p.add_argument("id")
    p.set_defaults(func=cmd_task_complete)

    p = sp_task_sub.add_parser("undo", help="Undo task completion")
    p.add_argument("id")
    p.set_defaults(func=cmd_task_undo)

    # -- Chore ----------------------------------------------------------------
    sp_chore = sub.add_parser("chore", help="Chore management")
    sp_chore_sub = sp_chore.add_subparsers(dest="subcommand", required=True)

    sp_chore_sub.add_parser("list", help="List chores").set_defaults(func=cmd_chore_list)

    p = sp_chore_sub.add_parser("execute", help="Execute a chore")
    p.add_argument("id")
    p.set_defaults(func=cmd_chore_execute)

    # -- Calendar -------------------------------------------------------------
    sp_calendar = sub.add_parser("calendar", help="Calendar")
    sp_calendar_sub = sp_calendar.add_subparsers(dest="subcommand", required=True)

    sp_calendar_sub.add_parser("ical", help="Export calendar as iCal").set_defaults(func=cmd_calendar_ical)

    return parser


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
