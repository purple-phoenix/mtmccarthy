"""Discovery, metadata, ordering, and publication-safety checks for AstroAI series."""
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest

import app as site


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERIES_SLUG = 'astroai-building-for-trust'
SERIES_PATH = f'/blog/series/{SERIES_SLUG}'
SITEMAP_NS = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
SYNTHETIC_SERIES_DATES = [
    '2026-07-28',
    '2026-07-29',
    '2026-07-30',
    '2026-07-31',
    '2026-08-01',
]


class _AnchorCollector(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.anchors = []
        self._href = None
        self._text = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self._href = dict(attrs).get('href')
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self._href is not None:
            text = ' '.join(''.join(self._text).split())
            self.anchors.append((self._href, text))
            self._href = None
            self._text = []


def _extract_json_ld(html):
    marker = '<script type="application/ld+json">'
    blocks = html.split(marker)[1:]
    return [json.loads(block.split('</script>', 1)[0]) for block in blocks]


def _parse_sitemap(xml_bytes):
    root = ElementTree.fromstring(xml_bytes)
    entries = {}
    for url in root.findall('s:url', SITEMAP_NS):
        loc = url.findtext('s:loc', namespaces=SITEMAP_NS)
        lastmod = url.findtext('s:lastmod', namespaces=SITEMAP_NS)
        entries[loc] = lastmod
    return entries


def _series_nav_html(html):
    match = re.search(
        r'<nav[^>]*aria-label="AstroAI series navigation"[^>]*>(.*?)</nav>',
        html,
        re.DOTALL,
    )
    return match.group(1) if match else ''


def _series_hub_cards(html):
    match = re.search(
        r'<ol[^>]*aria-label="AstroAI series articles"[^>]*>(.*?)</ol>',
        html,
        re.DOTALL,
    )
    return _AnchorCollector(match.group(1)).anchors if match else []


def _populate_synthetic_series(make_post, omit_indices=(), invalid_date_indices=()):
    slugs = list(site.BLOG_SERIES[SERIES_SLUG]['post_slugs'])
    for index, (slug, date) in enumerate(zip(slugs, SYNTHETIC_SERIES_DATES)):
        if index in omit_indices:
            continue
        actual_date = '2026-02-30' if index in invalid_date_indices else date
        make_post(
            slug,
            title=f'Synthetic Series Article {index + 1}',
            date=actual_date,
            body=f'Synthetic body for configured part {index + 1}.',
        )
    make_post(
        'unrelated-post',
        title='Unrelated Valid Post',
        date='2026-08-02',
        body='Independent article outside the series.',
    )
    return slugs


def test_astroai_series_has_all_five_posts_in_editorial_order():
    series = site.get_blog_series(SERIES_SLUG)

    assert series is not None
    assert [post['slug'] for post in series['posts']] == series['post_slugs']
    assert len(series['posts']) == 5
    assert [post['date'].strftime('%Y-%m-%d') for post in series['posts']] == [
        '2026-07-28', '2026-07-29', '2026-07-30', '2026-07-31', '2026-08-01'
    ]


def test_series_is_discoverable_from_home_blog_and_sitemap(client):
    for path in ('/', '/blog'):
        html = client.get(path).get_data(as_text=True)
        assert SERIES_PATH in html
        assert 'Building AstroAI for Trust and User Value' in html

    sitemap = client.get('/sitemap.xml').get_data(as_text=True)
    assert f'https://mattmccarthy.dev{SERIES_PATH}' in sitemap
    assert '<lastmod>2026-08-01</lastmod>' in sitemap


def test_series_hub_has_canonical_social_metadata_and_structured_list(client):
    html = client.get(SERIES_PATH).get_data(as_text=True)

    assert '<title>Building AstroAI for Trust and User Value - Matt McCarthy</title>' in html
    assert f'<link rel="canonical" href="https://mattmccarthy.dev{SERIES_PATH}">' in html
    assert '<meta property="og:title" content="Building AstroAI for Trust and User Value - Matt McCarthy">' in html
    assert '<meta name="twitter:description" content="How I approached trust, delivery evidence, human-reviewed content, product valuation, and beta-first growth while building AstroAI.">' in html

    marker = '<script type="application/ld+json">'
    blocks = html.split(marker)[1:]
    payloads = [json.loads(block.split('</script>', 1)[0]) for block in blocks]
    collection = next(item for item in payloads if item.get('@type') == 'CollectionPage')
    assert [item['position'] for item in collection['mainEntity']['itemListElement']] == [1, 2, 3, 4, 5]


def test_every_series_post_links_to_hub_and_adjacent_part(client):
    series = site.get_blog_series(SERIES_SLUG)

    for index, post in enumerate(series['posts']):
        html = client.get(f"/blog/{post['slug']}").get_data(as_text=True)
        assert SERIES_PATH in html
        assert f'Part {index + 1} of 5' in html
        if index > 0:
            assert f"/blog/{series['posts'][index - 1]['slug']}" in html
        if index < 4:
            assert f"/blog/{series['posts'][index + 1]['slug']}" in html
        assert '"isPartOf":' in html


def test_every_series_post_has_canonical_and_social_metadata(client):
    series = site.get_blog_series(SERIES_SLUG)

    for post in series['posts']:
        path = f"/blog/{post['slug']}"
        html = client.get(path).get_data(as_text=True)
        title = f"{post['title']} - Matt McCarthy"
        assert f"<title>{post['title']}</title>" in html
        assert f'<link rel="canonical" href="https://mattmccarthy.dev{path}">' in html
        assert f'<meta property="og:title" content="{title}">' in html
        assert f'<meta property="og:description" content="{post["excerpt"]}">' in html
        assert f'<meta name="twitter:description" content="{post["excerpt"]}">' in html
        assert '<meta property="og:type" content="article">' in html


def test_series_sources_do_not_contain_private_publication_details():
    slugs = site.BLOG_SERIES[SERIES_SLUG]['post_slugs'] + ['ai-brand-image-feedback-loop']
    text = '\n'.join(
        (PROJECT_ROOT / 'content' / 'blog' / f'{slug}.md').read_text(encoding='utf-8')
        for slug in slugs
    )
    forbidden = (
        '127.0.0.1', 'localhost', '/Users/', '192.168.', '10.0.', '100.',
        'feedback.json', 'OpenClaw', 'Karl', 'tailnet', 'API key',
    )
    for token in forbidden:
        assert token not in text


@pytest.mark.parametrize(('slug', 'expected', 'superseded'), [
    (
        'building-astroai-for-trust-not-ai-slop',
        (
            'If a reading is available, generate it from the computed chart.',
            'Save the structured chart along with any reading.',
        ),
        'Store the resulting placements and aspects as structured data.',
    ),
    (
        'building-astroai-for-trust-not-ai-slop',
        (
            'When this post went live on 1 August,',
            'compatibility links still worked for anyone who had the link',
            'A compatibility link includes both names and the full reading',
            'owner-controlled public links',
        ),
        'charts and related material are private by default',
    ),
    (
        'review-system-that-proves-what-shipped',
        ('Page metadata and canonical-link checks came later.',),
        'metadata and canonical links are present',
    ),
    (
        'building-a-private-social-content-studio',
        ('manually entered campaigns and topics',),
        'begins with a research record',
    ),
    (
        'building-a-private-social-content-studio',
        (
            'reviewed captions and images separately',
            'Notes on rejected images did not reach the image prompt until August 2.',
        ),
        'approve, revise, or reject the complete post as a unit',
    ),
    (
        'building-a-private-social-content-studio',
        (
            'a canary plan with a human go-ahead',
            'model comparison, not autonomous bulk publishing.',
            'could retry a send that may have failed',
            'If a send might have gone through, the scheduler now holds it for review.',
        ),
        'failure stops the path instead of triggering a burst of retries',
    ),
], ids=['chart-save-order', 'link-privacy', 'ci-timeline', 'research-entry-points',
        'review-history', 'canary-approval'])
def test_astroai_posts_render_corrected_claims(client, slug, expected, superseded):
    response = client.get(f'/blog/{slug}')

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for phrase in expected:
        assert phrase in html
    assert superseded not in html


def _assert_unrelated_post_works(client, sitemap_entries):
    response = client.get('/blog/unrelated-post')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Unrelated Valid Post' in html
    assert not _series_nav_html(html)
    payloads = _extract_json_ld(html)
    posting = next(item for item in payloads if item.get('@type') == 'BlogPosting')
    assert 'isPartOf' not in posting
    assert f'{site.SITE_URL}/blog/unrelated-post' in sitemap_entries


def test_synthetic_full_series_links_numbering_json_ld_and_sitemap(client, make_post):
    slugs = _populate_synthetic_series(make_post)

    series = site.get_blog_series(SERIES_SLUG)
    assert series is not None
    assert [post['slug'] for post in series['posts']] == slugs

    for index_path in ('/', '/blog'):
        html = client.get(index_path).get_data(as_text=True)
        assert SERIES_PATH in html
        assert 'A five-part product-building series' in html

    hub_resp = client.get(SERIES_PATH)
    assert hub_resp.status_code == 200
    hub_html = hub_resp.get_data(as_text=True)
    assert 'A five-part product-building series' in hub_html
    assert 'Read the five parts in order.' in hub_html
    hub_cards = _series_hub_cards(hub_html)
    assert [href for href, _ in hub_cards] == [f'/blog/{s}' for s in slugs]
    for position, (href, text) in enumerate(hub_cards, start=1):
        assert f'Part {position} of 5' in text
        assert client.get(href).status_code == 200

    collection = next(
        item for item in _extract_json_ld(hub_html) if item.get('@type') == 'CollectionPage'
    )
    items = collection['mainEntity']['itemListElement']
    assert [item['position'] for item in items] == [1, 2, 3, 4, 5]
    assert [item['url'] for item in items] == [f'{site.SITE_URL}/blog/{s}' for s in slugs]
    for item in items:
        assert client.get(urlsplit(item['url']).path).status_code == 200

    sitemap_entries = _parse_sitemap(client.get('/sitemap.xml').data)
    assert sitemap_entries.get(f'{site.SITE_URL}{SERIES_PATH}') == '2026-08-01'
    for slug in slugs:
        assert f'{site.SITE_URL}/blog/{slug}' in sitemap_entries

    for index, slug in enumerate(slugs):
        part = index + 1
        post_html = client.get(f'/blog/{slug}').get_data(as_text=True)
        nav_html = _series_nav_html(post_html)
        assert f'Part {part} of 5' in nav_html
        anchors = dict(_AnchorCollector(nav_html).anchors)
        assert SERIES_PATH in anchors
        assert client.get(SERIES_PATH).status_code == 200
        if index > 0:
            prev_href = f'/blog/{slugs[index - 1]}'
            assert anchors.get(prev_href) == f'← Part {part - 1}'
            assert client.get(prev_href).status_code == 200
        if index < 4:
            next_href = f'/blog/{slugs[index + 1]}'
            assert anchors.get(next_href) == f'Part {part + 1} →'
            assert client.get(next_href).status_code == 200
        posting = next(
            item for item in _extract_json_ld(post_html) if item.get('@type') == 'BlogPosting'
        )
        assert posting['isPartOf']['url'] == f'{site.SITE_URL}{SERIES_PATH}'

    _assert_unrelated_post_works(client, sitemap_entries)


@pytest.mark.parametrize(
    ('omit_indices', 'invalid_date_indices', 'unavailable_index', 'expected_lastmod'),
    [
        ((2,), (), 2, '2026-08-01'),
        ((), (2,), 2, '2026-08-01'),
        ((), (4,), 4, '2026-07-31'),
    ],
    ids=['missing-middle-post', 'invalid-middle-date', 'invalid-last-date'],
)
def test_partial_series_uses_available_numbering_links_hub_copy_and_sitemap(
    client, make_post, omit_indices, invalid_date_indices, unavailable_index, expected_lastmod
):
    all_slugs = _populate_synthetic_series(
        make_post,
        omit_indices=omit_indices,
        invalid_date_indices=invalid_date_indices,
    )
    unavailable_slug = all_slugs[unavailable_index]
    available_slugs = [slug for i, slug in enumerate(all_slugs) if i != unavailable_index]

    series = site.get_blog_series(SERIES_SLUG)
    assert series is not None
    assert [post['slug'] for post in series['posts']] == available_slugs

    assert client.get(f'/blog/{unavailable_slug}').status_code == 404

    for index_path in ('/', '/blog'):
        html = client.get(index_path).get_data(as_text=True)
        assert SERIES_PATH in html
        assert 'A four-part product-building series' in html
        assert 'five-part' not in html.lower()

    hub_resp = client.get(SERIES_PATH)
    assert hub_resp.status_code == 200
    hub_html = hub_resp.get_data(as_text=True)
    assert 'A four-part product-building series' in hub_html
    assert 'Read the four parts in order.' in hub_html
    assert 'five-part' not in hub_html.lower()
    assert 'five parts' not in hub_html.lower()
    assert unavailable_slug not in hub_html
    assert 'Part 5 of 4' not in hub_html
    hub_cards = _series_hub_cards(hub_html)
    assert [href for href, _ in hub_cards] == [f'/blog/{s}' for s in available_slugs]
    for position, (href, text) in enumerate(hub_cards, start=1):
        assert f'Part {position} of 4' in text
        assert client.get(href).status_code == 200

    collection = next(
        item for item in _extract_json_ld(hub_html) if item.get('@type') == 'CollectionPage'
    )
    items = collection['mainEntity']['itemListElement']
    assert [item['position'] for item in items] == [1, 2, 3, 4]
    assert [item['url'] for item in items] == [
        f'{site.SITE_URL}/blog/{s}' for s in available_slugs
    ]
    for item in items:
        assert client.get(urlsplit(item['url']).path).status_code == 200

    sitemap_entries = _parse_sitemap(client.get('/sitemap.xml').data)
    assert sitemap_entries.get(f'{site.SITE_URL}{SERIES_PATH}') == expected_lastmod
    assert f'{site.SITE_URL}/blog/{unavailable_slug}' not in sitemap_entries
    for slug in available_slugs:
        assert f'{site.SITE_URL}/blog/{slug}' in sitemap_entries

    for index, slug in enumerate(available_slugs):
        part = index + 1
        post_html = client.get(f'/blog/{slug}').get_data(as_text=True)
        nav_html = _series_nav_html(post_html)
        assert f'Part {part} of 4' in nav_html
        assert 'Part 5 of 4' not in nav_html
        assert unavailable_slug not in nav_html
        anchors = _AnchorCollector(nav_html).anchors
        anchor_map = dict(anchors)
        assert SERIES_PATH in anchor_map
        assert client.get(SERIES_PATH).status_code == 200
        expected_nav_hrefs = {SERIES_PATH}
        if index > 0:
            prev_href = f'/blog/{available_slugs[index - 1]}'
            expected_nav_hrefs.add(prev_href)
            assert anchor_map.get(prev_href) == f'← Part {part - 1}'
            assert client.get(prev_href).status_code == 200
        if index < len(available_slugs) - 1:
            next_href = f'/blog/{available_slugs[index + 1]}'
            expected_nav_hrefs.add(next_href)
            assert anchor_map.get(next_href) == f'Part {part + 1} →'
            assert client.get(next_href).status_code == 200
        assert set(anchor_map) == expected_nav_hrefs

        posting = next(
            item for item in _extract_json_ld(post_html) if item.get('@type') == 'BlogPosting'
        )
        assert posting['isPartOf']['url'] == f'{site.SITE_URL}{SERIES_PATH}'
        assert client.get(urlsplit(posting['isPartOf']['url']).path).status_code == 200

    _assert_unrelated_post_works(client, sitemap_entries)


def test_partial_series_article_navigation_numbers_from_available_posts(client, make_post):
    all_slugs = _populate_synthetic_series(make_post, omit_indices=(2,))
    available_slugs = [slug for i, slug in enumerate(all_slugs) if i != 2]

    part_two_nav = _series_nav_html(client.get(f'/blog/{available_slugs[1]}').get_data(as_text=True))
    assert 'Part 2 of 4' in part_two_nav
    assert dict(_AnchorCollector(part_two_nav).anchors)[f'/blog/{available_slugs[2]}'] == 'Part 3 →'

    part_four_nav = _series_nav_html(client.get(f'/blog/{available_slugs[3]}').get_data(as_text=True))
    assert 'Part 4 of 4' in part_four_nav
    assert 'Part 5 of 4' not in part_four_nav
    assert dict(_AnchorCollector(part_four_nav).anchors)[f'/blog/{available_slugs[2]}'] == '← Part 3'


def test_single_available_series_post_uses_singular_copy_and_no_neighbor_links(client, make_post):
    all_slugs = _populate_synthetic_series(make_post, omit_indices=(1, 2, 3, 4))
    only_slug = all_slugs[0]

    hub_resp = client.get(SERIES_PATH)
    assert hub_resp.status_code == 200
    hub_html = hub_resp.get_data(as_text=True)
    assert 'A one-part product-building series' in hub_html
    assert 'five-part' not in hub_html.lower()
    assert 'five parts' not in hub_html.lower()
    assert 'one parts' not in hub_html.lower()
    hub_cards = _series_hub_cards(hub_html)
    assert [href for href, _ in hub_cards] == [f'/blog/{only_slug}']
    assert 'Part 1 of 1' in hub_cards[0][1]
    assert client.get(hub_cards[0][0]).status_code == 200

    post_html = client.get(f'/blog/{only_slug}').get_data(as_text=True)
    nav_html = _series_nav_html(post_html)
    assert 'Part 1 of 1' in nav_html
    assert dict(_AnchorCollector(nav_html).anchors) == {SERIES_PATH: site.BLOG_SERIES[SERIES_SLUG]['title']}

    sitemap_entries = _parse_sitemap(client.get('/sitemap.xml').data)
    assert sitemap_entries.get(f'{site.SITE_URL}{SERIES_PATH}') == '2026-07-28'
    _assert_unrelated_post_works(client, sitemap_entries)


def test_empty_series_returns_404_and_drops_sitemap_and_banners(client, make_post):
    all_slugs = _populate_synthetic_series(
        make_post,
        omit_indices=(0, 1, 3, 4),
        invalid_date_indices=(2,),
    )

    assert site.get_blog_series(SERIES_SLUG) is None

    hub_resp = client.get(SERIES_PATH)
    assert hub_resp.status_code == 404
    hub_html = hub_resp.get_data(as_text=True)
    assert 'Page not found' in hub_html
    assert '<meta name="robots" content="noindex">' in hub_html
    assert not [
        item for item in _extract_json_ld(hub_html) if item.get('@type') == 'CollectionPage'
    ]

    for index_path in ('/', '/blog'):
        resp = client.get(index_path)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert SERIES_PATH not in html
        assert 'Building AstroAI for Trust and User Value' not in html
        assert 'Unrelated Valid Post' in html

    for slug in all_slugs:
        assert client.get(f'/blog/{slug}').status_code == 404

    sitemap_entries = _parse_sitemap(client.get('/sitemap.xml').data)
    assert f'{site.SITE_URL}{SERIES_PATH}' not in sitemap_entries
    for slug in all_slugs:
        assert f'{site.SITE_URL}/blog/{slug}' not in sitemap_entries

    _assert_unrelated_post_works(client, sitemap_entries)
