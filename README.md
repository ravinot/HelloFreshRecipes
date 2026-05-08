# HelloFreshRecipes (AU Fork)

Download all HelloFresh Australia recipes as nicely formatted PDF cards — one per recipe, with images, ingredients, and step-by-step instructions.

Forked from [dcragusa/HelloFreshRecipes](https://github.com/dcragusa/HelloFreshRecipes).

## Changes from upstream

- **Token-based authentication** — no more hardcoded username/password. Uses a Bearer token extracted from your browser's DevTools.
- **HelloFresh Australia** — configured for the AU locale and API endpoint.
- **Graceful error handling** — token expiry detection, API result-window limits, and partial-save on failure.
- **Cross-platform font support** — automatically finds a Unicode TTF font on macOS, Windows, and Linux (falls back to Helvetica).
- **Resilient image downloads** — skips missing/broken images instead of crashing.
- **Updated dependencies** — unpinned versions where safe; requires Python 3.7+.

## Setup

```bash
pip install -r requirements.txt
```

## Authentication

The script needs a Bearer token from your HelloFresh session. The original login endpoint no longer works, so you grab the token from your browser:

1. Open https://www.hellofresh.com.au/login and log in.
2. Open DevTools (**Cmd+Option+I**) → **Network** tab.
3. Find any request with an `Authorization` header.
4. Copy the value after `Bearer ` (the `eyJ...` part).

Then provide it via **one** of these methods (in priority order):

```bash
# Save to a file (reused on future runs)
echo "eyJ..." > .hf_token

# Pass as a CLI argument
python3 hfrecipes.py --token "eyJ..."

# Pass as an environment variable
HF_TOKEN="eyJ..." python3 hfrecipes.py
```

## Usage

```bash
python3 hfrecipes.py
```

This will:
1. Fetch all available recipes from the API (saved to `recipes.json`).
2. Generate a PDF card for each recipe in the `recipes/` directory.

Previously downloaded recipes are skipped, so you can safely re-run after getting a fresh token.

## License

See [LICENSE](LICENSE).
