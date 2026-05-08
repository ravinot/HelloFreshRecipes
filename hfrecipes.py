import os
import sys
import json
import math
import base64
import time
import shutil
from multiprocessing import Pool

import requests
from fpdf import FPDF

TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.hf_token')
LOGIN_HINT = 'https://www.hellofresh.com.au/login'
API_LINK = 'https://www.hellofresh.com.au/gw/api/recipes/search'
IMAGE_BASE = 'https://img.hellofresh.com/f_jpg,fl_lossy,w_600/hellofresh_s3'
COMMON_INGREDIENTS = ['Salt', 'Pepper', 'Sugar', 'Butter']  # don't include these in the ingredient list


class AttrDict(dict):
    # access data by dot notation e.g. {'a': 1} -> d.a = 1
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.__dict__ = self

    def __getattr__(self, name):
        return self.get(name, None)


def get_or_make_dir(base_path, dir_name):
    directory = os.path.join(base_path, dir_name)
    os.makedirs(directory, exist_ok=True)
    return directory


def _worker_init(font_path):
    """Called once per worker process to set the font path global."""
    global _FONT_PATH
    _FONT_PATH = font_path


class HelloFreshRecipes:

    s = requests.Session()
    s.params.update({
        'locale': 'en-AU',
        'country': 'AU'
    })
    s.headers.update({
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                      'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'Accept': 'application/json',
    })

    def __init__(self):
        self.RECIPE_DIR = get_or_make_dir(os.path.abspath('.'), 'recipes')
        self.TEMP_DIR = get_or_make_dir(os.path.abspath('.'), 'tmp')
        self.ACCESS_TOKEN = None  # obtain later

    def login(self):
        token = None

        # 1. --token CLI argument
        for i, arg in enumerate(sys.argv[1:], 1):
            if arg == '--token' and i < len(sys.argv) - 1:
                token = sys.argv[i + 1]
                break
            elif arg.startswith('--token='):
                token = arg.split('=', 1)[1]
                break

        # 2. HF_TOKEN environment variable
        if not token:
            token = os.environ.get('HF_TOKEN', '').strip()

        # 3. Cached token file
        if not token and os.path.isfile(TOKEN_FILE):
            with open(TOKEN_FILE) as f:
                token = f.read().strip()
            if token:
                print('Using cached access token.')

        # 4. Guide the user — no interactive prompt (avoids paste issues)
        if not token:
            print()
            print('No token found. Get your access token from DevTools:')
            print(f'  1. Open {LOGIN_HINT} in your real browser and log in.')
            print('  2. Open DevTools (Cmd+Option+I) → Network tab.')
            print('  3. Find any request with an Authorization request header.')
            print('  4. Copy the value after "Bearer " (the eyJ... part).')
            print()
            print('Then run ONE of the following:')
            print(f'  echo "eyJ..." > {TOKEN_FILE}   # save for all future runs')
            print('  python3 hfrecipes.py --token "eyJ..."   # one-off')
            print('  HF_TOKEN="eyJ..." python3 hfrecipes.py  # via env var')
            print()
            sys.exit(1)

        # Strip "Bearer " prefix if copied from the header value
        if token.lower().startswith('bearer '):
            token = token[7:].strip()

        with open(TOKEN_FILE, 'w') as f:
            f.write(token)
        return token

    @staticmethod
    def token_expires_in(token):
        """Return seconds until token expiry (negative if already expired)."""
        try:
            payload = json.loads(base64.urlsafe_b64decode(token.split('.')[1] + '=='))
            return payload['exp'] - int(time.time())
        except Exception:
            return None

    def collect_recipes(self):

        self.ACCESS_TOKEN = self.login()

        secs = self.token_expires_in(self.ACCESS_TOKEN)
        if secs is not None and secs < 60:
            print(f'ERROR: Token expires in {secs}s — get a fresh token first.')
            sys.exit(1)
        if secs is not None:
            print(f'Token valid for {secs // 60}m {secs % 60}s.')

        print('Collecting recipes...')
        all_recipes = []
        i = 0

        while True:
            # Warn if token is about to expire
            secs = self.token_expires_in(self.ACCESS_TOKEN)
            if secs is not None and secs < 90:
                print(f'WARNING: Token expires in {secs}s — saving partial results and stopping.')
                break

            data_payload = {'offset': i * 250, 'limit': 250}  # 250 max items per call
            data_header = {'Authorization': f'Bearer {self.ACCESS_TOKEN}'}

            resp = self.s.get(API_LINK, headers=data_header, params=data_payload)
            # The API has a limit on the result window (usually 10,000).
            # If we hit that, we need to use a different search strategy or filter.
            # For now, we'll stop gracefully.
            if resp.status_code == 500 and 'Result window is too large' in resp.text:
                print(f'Reached API limit (Result window too large). Saving {len(all_recipes)} recipes.')
                break
            if resp.status_code == 401 or resp.status_code == 500:
                secs = self.token_expires_in(self.ACCESS_TOKEN)
                if secs is not None and secs <= 0:
                    print(f'Token expired mid-collection. Saving {len(all_recipes)} recipes so far.')
                    print('Get a fresh token and re-run to continue from where you left off.')
                    break
                raise Exception(f'API error {resp.status_code}: {resp.text[:200]}')
            if resp.status_code != 200:
                raise Exception(f'API error {resp.status_code}: {resp.text[:200]}')

            recipes = resp.json()['items']
            all_recipes.extend(recipes)
            print(f'  Fetched {len(all_recipes)} recipes...')

            if len(recipes) < 250:
                # we have reached end of recipes
                break

            i += 1

        with open('recipes.json', 'w') as f:
            json.dump(all_recipes, f)
        print(f'Saved {len(all_recipes)} recipes to recipes.json.')

    def save_image(self, full_url, name, ext):
        """Download an image from full_url; returns local path or None on 404."""
        name = f'{name}.{ext}'
        path = os.path.join(self.TEMP_DIR, name)
        if os.path.isfile(path):
            return path

        try:
            resp = self.s.get(full_url, stream=True, timeout=10)
        except Exception:
            return None  # network error — skip image
        if resp.status_code == 200:
            with open(path, 'wb') as f:
                for chunk in resp:
                    f.write(chunk)
            return path
        return None  # 404 etc. — skip image silently

    @staticmethod
    def get_ingredient_details(recipe, idx):
        amount_details = recipe.yields[0]['ingredients'][idx]
        amount = amount_details['amount']
        pluralise = 's' if amount is not None and amount > 1 else ''
        amount = str(amount).replace('0.25', '¼').replace('0.5', '½').replace('0.75', '¾')
        units = amount_details['unit']
        name = recipe.ingredients[idx]['name']
        if units is None:
            return name, ''
        if units == 'unit':
            return amount, name
        else:
            return f'{amount} {units}{pluralise}', name

    @staticmethod
    def write(pdf, size, x, y, text):
        pdf.set_font_size(size)
        pdf.set_xy(x, y)
        pdf.write(0, text)
        return pdf

    @staticmethod
    def multi_cell(pdf, size, x, y, width, height, text):
        pdf.set_font_size(size)
        pdf.set_xy(x, y)
        pdf.multi_cell(width, height, text)
        return pdf

    @staticmethod
    def prepare_str(string, filename=False):
        if string is None:
            return ''
        string = string.replace('\n', ' ').replace(u'\u2060', '')
        if filename:
            # not allowed in Windows filenames
            string = string.replace('\"', '\'').replace(u'*', '')
        return string

    def setup_font(self):
        """Copy a Unicode TTF font to tmp/ so fpdf can write its .pkl cache there."""
        _FONT_SOURCES = [
            r'C:\Windows\Fonts\segoeui.ttf',
            '/Library/Fonts/Arial Unicode.ttf',
            '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        ]
        dest = os.path.join(self.TEMP_DIR, 'body.ttf')
        if not os.path.isfile(dest):
            for src in _FONT_SOURCES:
                if os.path.isfile(src):
                    shutil.copyfile(src, dest)
                    break
        if os.path.isfile(dest):
            # Pre-warm the pickle in the main process so workers can reuse it
            _pdf = FPDF()
            _pdf.add_font('body', '', dest, uni=True)
            return dest
        return None  # fall back to built-in Helvetica

    def process_all_recipes(self):
        font_path = self.setup_font()
        with open('recipes.json', 'r') as f:
            recipes = json.load(f)
        # Use 2 workers — enough for speed without hammering the CDN
        with Pool(2, initializer=_worker_init, initargs=(font_path,)) as pool:
            pool.map(self.process_recipe, recipes)

    def process_recipe(self, recipe):

        recipe = AttrDict(recipe)

        # malformed recipes
        if not recipe.steps or not recipe.ingredients:
            return

        if ' with' in recipe.name:
            recipe.name, remainder = recipe.name.split(' with')
            recipe.headline = 'With' + remainder

        dest_dir = self.RECIPE_DIR if recipe.author is None else get_or_make_dir(self.RECIPE_DIR, recipe.author)
        path = os.path.join(dest_dir, self.prepare_str(f'{recipe.name}.pdf', True))
        if os.path.exists(path):
            return

        print(f'Processing {recipe.name}...')

        pdf = FPDF(orientation='P', unit='mm', format='A4')
        _fp = globals().get('_FONT_PATH')
        if _fp and os.path.isfile(_fp):
            pdf.add_font('body', '', _fp, uni=True)
            pdf.set_font('body')
        else:
            pdf.set_font('Helvetica')
        pdf.set_auto_page_break(False)
        pdf.add_page()

        # Title, description, other attributes
        pdf = self.write(pdf, 14, 10, 15, self.prepare_str(recipe.name))
        pdf = self.write(pdf, 10, 10, 20, self.prepare_str(recipe.headline))
        pdf = self.write(pdf, 10, 10, 25, f'For 2 people, {recipe.nutrition[1]["amount"]} cal per serving')
        pdf = self.multi_cell(pdf, 7, 10, 30, 110, 4, self.prepare_str(recipe['description']))

        # Main illustrative image
        if recipe.imagePath:
            url = IMAGE_BASE + recipe.imagePath
            img = self.save_image(url, self.prepare_str(f'{recipe.slug}-main', True), 'jpg')
            if img:
                pdf.image(img, x=125, y=10, w=72)

        # Ingredients
        num_ingr = 0
        for idx, ingr in enumerate(recipe.ingredients):
            if ingr['name'] in COMMON_INGREDIENTS:
                continue

            if ingr.get('imagePath'):
                url = IMAGE_BASE + ingr['imagePath']
                img = self.save_image(url, self.prepare_str(ingr['name'], True), 'jpg')
                if img:
                    pdf.image(img, x=10 + 46*(num_ingr % 4), y=62 + 13*math.floor(num_ingr/4), h=12)

            ln_1, ln_2 = self.get_ingredient_details(recipe, idx)
            pdf = self.write(pdf, 9, 22 + 46*(num_ingr % 4), 66 + 13*math.floor(num_ingr/4), ln_1)
            pdf = self.write(pdf, 7, 22 + 46*(num_ingr % 4), 70 + 13*math.floor(num_ingr/4), ln_2)
            num_ingr += 1

        # Recipe steps
        steps_y = 67 + 13*math.ceil(num_ingr/4)

        for idx, step in enumerate(recipe.steps):
            if step['images'] and step['images'][0].get('path'):
                url = IMAGE_BASE + step['images'][0]['path']
                img = self.save_image(
                    url, self.prepare_str(f'{recipe.slug}-step_{idx}', True), 'jpg'
                )
                if img:
                    pdf.image(img, x=10, y=steps_y + (idx*26), w=36)
            pdf = self.multi_cell(pdf, 10, 50, steps_y + (idx*26), 145, 4, self.prepare_str(step['instructions']))

        pdf.output(path)
        print(f'Output {recipe.name}')


if __name__ == '__main__':
    api = HelloFreshRecipes()
    api.collect_recipes()
    api.process_all_recipes()
