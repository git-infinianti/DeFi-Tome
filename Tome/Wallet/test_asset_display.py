from django.template import Context, Template
from django.test import SimpleTestCase

from Wallet.asset_display import bare_name, mark, names_in, short_name, shorten


def render(template, **context):
    return Template(template).render(Context(context))


class NameTests(SimpleTestCase):
    def test_short_name_and_kind(self):
        for full, bare, kind, text in (
            ('EVR', 'EVR', '', 'EVR'),
            ('TOME0808', 'TOME0808', 'Main', 'TOME0808'),
            ('TOME0808/SUB', 'SUB', 'Sub', 'SUB'),
            ('ROOT/PARENT/CHILD', 'CHILD', 'Sub', 'CHILD'),
            ('ROOT/SUB#Sunset', 'Sunset', 'Unique', 'Sunset (unique)'),
            ('GALLERY#1', 'GALLERY #1', 'Unique', 'GALLERY #1 (unique)'),
            ('ROOT~NEWS', 'NEWS', 'Channel', 'NEWS (channel)'),
            ('$EQUITY', 'EQUITY', 'Members-only', 'EQUITY (members-only)'),
            ('#KYC', 'KYC', 'Badge', 'KYC (badge)'),
            ('#KYC/#US', 'US', 'Sub badge', 'US (sub badge)'),
            ('ROOT/SUB!', 'SUB', 'Control', 'SUB (control)'),
            ('', '', '', ''),
        ):
            with self.subTest(full):
                self.assertEqual((bare_name(full), mark(full), short_name(full)), (bare, kind, text))

    def test_names_in_a_sentence(self):
        for full, short in (
            ('Swapped 5 TOME0808/SUB for 1 EVR.', 'Swapped 5 SUB for 1 EVR.'),
            ('You now follow GALLERY#SUNSET.', 'You now follow SUNSET (unique).'),
            ('Whoever has ROOT/SUB! can make more', 'Whoever has SUB (control) can make more'),
        ):
            self.assertEqual(shorten(full), short)

    def test_other_words_stay(self):
        for text in ('SOLD! 3/10 left', 'SUB / DEFITOME is open', 'See https://X.COM/ABC/DEF', 'N/A', 'on 2026/12/30', '<b>'):
            self.assertEqual(shorten(text), text)
            self.assertEqual(names_in(text), [])


class TagTests(SimpleTestCase):
    """Works without loading anything, as on every page."""

    def test_label_keeps_the_full_name_within_reach(self):
        page = render('{{ name|asset_label }}', name='ROOT/SUB')
        self.assertHTMLEqual(page, '<span class="asset-name" data-asset="ROOT/SUB" title="Sub asset: ROOT/SUB">SUB</span> <span class="asset-mark">Sub</span>')

    def test_names_from_other_sites_are_escaped(self):
        for text in ('{{ name|asset_label }}', '{{ name|shorten }}', '{% full_names name %}', '{% pair_label name name %}'):
            self.assertNotIn('<img', render(text, name='A/<img src=x>'))

    def test_pair(self):
        page = render('{% pair_label "ROOT/SUB" "EVR" %}')
        self.assertIn('SUB</span>/<span', page)
        self.assertIn('<span class="asset-mark">Sub</span>', page)

    def test_full_names_only_where_something_was_left_out(self):
        self.assertEqual(render('{% full_names "ROOT" "EVR" %}'), '')
        self.assertIn('<code>ROOT/SUB</code>', render('{% full_names "ROOT/SUB" "EVR" %}'))
        self.assertIn('<code>ROOT/SUB</code>', render('{% full_names_in text %}', text='Send 5 ROOT/SUB?'))
