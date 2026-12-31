"""Pages of another copy of DeFi Tome, made safe to show at the address of this one.

Whatever a page of ours says, the browser trusts with the wallet of the person who looks at it. So a page from elsewhere is
taken apart and only its text, its boxes and its forms are put together again. Nothing in it can run, its scripts are only
names of our own, its links and forms lead back to that copy, and no field in it can be a password.
"""
import html
import json
import re
from html.parser import HTMLParser

TAGS = frozenset(
    'a article aside b br button caption code dd details div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 header hr i iframe img '
    'input label legend li main meter nav ol optgroup option output p pre progress section select small span strong sub summary sup table '
    'tbody td textarea tfoot th thead time tr ul'.split()
)
VOID = frozenset('br hr img input'.split())
# Their content goes too.
DROPPED = frozenset('script style template noscript svg math object embed title head'.split())
ATTRIBUTES = frozenset(
    'alt checked class colspan cols datetime disabled for height hidden high id inputmode label lang low max maxlength method min minlength multiple '
    'name open optimum placeholder readonly required role rows rowspan scope selected size start step tabindex title type value width'.split()
)
ADDRESSES = frozenset(('href', 'src', 'action'))
INPUTS = frozenset(('hidden', 'text', 'number', 'range', 'checkbox', 'radio', 'submit'))
SCRIPT = re.compile(r'/static/js/((?:lucky|poker|quibloom|frontier|dec|asset)[a-z-]{0,40}\.js)(?:\?.*)?')
STYLE = re.compile(r'(?:lucky|poker|quibloom|frontier|dec|casino|arcade)[a-z-]{0,40}\.css')
PICTURE = re.compile(r'/static/[A-Za-z0-9_/-]{1,150}\.(?:png|svg|webp)(?:\?[A-Za-z0-9=._-]{0,40})?')
# Where a page of the games leads. The rest of that copy is not for people from here.
GAMES = re.compile(r'/arcade/(?!over/|elsewhere/)[^\s\\]*')
HTML_IN_JSON = frozenset(('card', 'upkeep', 'html'))
MAX_DEPTH = 40


class Links:
    """Turns the addresses in a page of another copy into ones that lead to it through this site."""

    def __init__(self, door, elsewhere, own_origins=()):
        # door: what goes in front of its addresses. elsewhere: what it calls itself. own_origins: what it may call this site.
        self.door, self.elsewhere, self.own_origins = door, elsewhere, own_origins

    def to(self, address):
        """The address to use here, or None for one that leads nowhere it should."""
        address = re.sub(r'[\x00-\x20\x7f]', '', address)
        if address == '' or address[0] in '?#':
            return address
        for origin in self.own_origins:
            # What only this site can do: pay, and the arcade itself.
            if address.startswith(f'{origin}/arcade/elsewhere/') or address == f'{origin}/arcade/':
                address = address[len(origin):]
                return None if self._climbs(address) else address
        if address.startswith(self.elsewhere + '/'):
            address = address[len(self.elsewhere):]
        if self._climbs(address):
            return None
        if GAMES.fullmatch(address):
            return self.door + address
        if address.startswith('/wallet/'):
            return f'{self.door}/arcade/guest/wallet/'
        # The network is the same on both sites, and our own explorer needs no trust.
        return address if re.fullmatch(r'/explorer/[A-Za-z0-9/?=&_-]*', address) else None

    @staticmethod
    def _climbs(address):
        path = address.split('?')[0].lower()
        return '..' in path or '//' in path or '\\' in path or '%' in path

    def in_text(self, text):
        """A text that a script may use as an address. Ordinary words stay as they are."""
        bare = re.sub(r'[\x00-\x20\x7f]', '', text)
        if bare in self.own_origins:
            return bare  # where a guest comes from, to read
        if re.match(r'(?:[/\\]|[a-z][a-z0-9+.-]*:[/\\]|javascript:|data:)', bare, re.I) or '../' in bare or '..\\' in bare:
            return self.to(text) or ''
        return text


class _Cleaner(HTMLParser):
    def __init__(self, links, token):
        super().__init__(convert_charrefs=True)
        self.links, self.token = links, token
        self.out, self.open, self.dropping, self.scripts, self.data = [], [], [], [], None

    def handle_starttag(self, tag, attrs):
        # Of two with the same name, a browser takes the first.
        attrs = {name: next(value or '' for other, value in attrs if other == name) for name in dict(attrs)}
        if self.dropping:
            if tag == self.dropping[-1]:
                self.dropping.append(tag)
            return
        if tag == 'script':
            found = SCRIPT.fullmatch(attrs.get('src', ''))
            if found and found[1] not in self.scripts:
                self.scripts.append(found[1])
            if attrs.get('type') == 'application/json' and re.fullmatch('[a-z0-9-]{1,40}', attrs.get('id', '')):
                self.data = (attrs['id'], [])
        if tag in DROPPED:
            self.dropping.append(tag)
            return
        if tag not in TAGS or len(self.open) >= 200:
            return
        if tag == 'input' and attrs.get('type', 'text').lower() not in INPUTS:
            return
        if tag == 'iframe' and not GAMES.fullmatch(attrs.get('src', '')):
            return
        kept = []
        for name, value in attrs.items():
            if name in ADDRESSES:
                if name == 'src' and tag == 'img' and PICTURE.fullmatch(value) and '..' not in value and '//' not in value:
                    kept.append((name, value))
                    continue
                if (tag, name) not in (('a', 'href'), ('form', 'action'), ('img', 'src'), ('iframe', 'src')):
                    continue
                address = self.links.to(value)
                if address and tag == 'form' and address[0] == '/' and not address.startswith(self.links.door + '/'):
                    # A form with our token in it must never do something here, whatever its button says.
                    address = None
                if address is None:
                    if tag != 'form':
                        continue
                    address = ''
                kept.append((name, address))
            elif name in ATTRIBUTES or re.fullmatch(r'aria-[a-z]{1,30}', name):
                kept.append((name, value))
            elif re.fullmatch(r'data-[a-z0-9-]{1,40}', name):
                kept.append((name, self.token if name == 'data-csrf' else self.links.in_text(value)))
        if tag == 'form':
            if not any(name == 'action' for name, _ in kept):
                kept.append(('action', ''))
            method = attrs.get('method', 'get').lower()
            kept = [one for one in kept if one[0] != 'method'] + [('method', 'post' if method == 'post' else 'get')]
        if tag == 'input' and attrs.get('name') == 'csrfmiddlewaretoken':
            kept = [('type', 'hidden'), ('name', 'csrfmiddlewaretoken'), ('value', self.token)]
        elif tag in ('input', 'textarea'):
            # So that a browser never fills in what it keeps for this site.
            kept.append(('autocomplete', 'off'))
        self.out.append(f'<{tag}{"".join(f" {name}={self._quoted(value)}" for name, value in kept)}>')
        if tag not in VOID:
            self.open.append(tag)

    @staticmethod
    def _quoted(value):
        return f'"{html.escape(value)}"'

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and tag in TAGS or tag in DROPPED:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.dropping:
            if tag == self.dropping[-1]:
                self.dropping.pop()
                if self.data and tag == 'script':
                    self._put_data()
            return
        if tag not in self.open:
            return
        # Close what was left open inside, so that nothing gets out of the box it is in.
        while self.open:
            last = self.open.pop()
            self.out.append(f'</{last}>')
            if last == tag:
                break

    def _put_data(self):
        name, parts = self.data
        self.data = None
        try:
            value = clean_data(json.loads(''.join(parts)), self.links, self.token)
        except (ValueError, RecursionError):
            return
        text = json.dumps(value).replace('<', '\\u003C').replace('>', '\\u003E').replace('&', '\\u0026')
        self.out.append(f'<script type="application/json" id="{name}">{text}</script>')

    def handle_data(self, data):
        if self.data and self.dropping == ['script']:
            self.data[1].append(data)
        elif not self.dropping:
            self.out.append(html.escape(data))


def clean_html(text, links, token):
    """(html, names of our own scripts that it uses)"""
    cleaner = _Cleaner(links, token)
    cleaner.feed(text)
    cleaner.close()
    cleaner.out += [f'</{tag}>' for tag in reversed(cleaner.open)]
    return ''.join(cleaner.out), cleaner.scripts


def clean_data(value, links, token, name='', depth=0):
    """An answer for a script of ours: the same, with addresses that lead back and pieces of pages that are safe."""
    if depth > MAX_DEPTH:
        raise ValueError('Too deep.')
    if isinstance(value, dict):
        return {key: clean_data(one, links, token, key, depth + 1) for key, one in value.items()}
    if isinstance(value, list):
        return [clean_data(one, links, token, name, depth + 1) for one in value]
    if isinstance(value, str):
        return clean_html(value, links, token)[0] if name in HTML_IN_JSON else links.in_text(value)
    return value
