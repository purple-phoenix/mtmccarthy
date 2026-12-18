"""Every link the site builds to a blog post opens that same post.

A post's slug is its file name, so it can hold characters that mean something
in a URL. A file named `plain#frag.md` linked as `/blog/plain#frag` opens the
`plain` post, because the browser drops everything after `#`. Each test below
follows a link the way a browser would and checks which post's title comes back.
"""
import html
import json
import re
from urllib.parse import quote, urljoin, urlsplit
from xml.etree import ElementTree

import pytest

import app as site

ORIGIN = 'https://publication.example'

# Characters that look like URL syntax: `#` and `?` cut the path short, and a
# literal `%23` must not be read as an encoded `#`.
URL_SYNTAX_POSTS = {
    'plain': 'Plain stem',
    'plain#frag': 'Hash in the name',
    'plain?q=1': 'Question mark in the name',
    'plain%23frag': 'Literal percent 23 in the name',
}

# Chosen before the fix was written and not used while writing it.
HELD_OUT_POSTS = {
    'lecture notes 2': 'Spaces in the name',
    'q&a session': 'Ampersand in the name',
    'naïve-bayes': 'Accented letter in the name',
    'tōkyō': 'Macron letters in the name',
    'c++ tips': 'Plus signs in the name',
    "it's #1": 'Apostrophe and hash in the name',
}

POST_SETS = pytest.mark.parametrize(
    'posts', [URL_SYNTAX_POSTS, HELD_OUT_POSTS], ids=['url-syntax', 'held-out'])

POST_TITLE = re.compile(r'<h1 class="text-4xl md:text-5xl font-bold mb-4">(.*?)</h1>', re.S)
HREF = re.compile(r'href="([^"]*)"')
# Characters a URL may carry literally (RFC 3986 unreserved, reserved and `%`).
POST_PATH = re.compile(r'(?:https?://[^/]+)?/blog/(?!category/|series/)')
URL_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]*")


@pytest.fixture
def origin(monkeypatch):
    monkeypatch.setattr(site, 'SITE_URL', ORIGIN)


@pytest.fixture
def write_posts(make_post):
    def _write(posts):
        # Distinct dates give a fixed order, newest first.
        for day, (slug, title) in enumerate(posts.items(), start=1):
            make_post(slug, title=title, date=f'2024-05-{day:02d}')
        return {slug: title for slug, title in posts.items()}
    return _write


def follow(client, href, base=ORIGIN + '/'):
    """Open a link as a browser does and return the title of the post it shows.

    The browser resolves the link against the page, drops the fragment, and
    percent-encodes characters a path or query cannot hold (space, quotes,
    non-ASCII), leaving `%` as it is. Redirects are followed the same way.
    """
    for _ in range(3):
        parts = urlsplit(urljoin(base, href))
        if f'{parts.scheme}://{parts.netloc}' != ORIGIN:
            return f'left the site: {parts.scheme}://{parts.netloc}'
        target = quote(parts.path, safe="/:@!$&'()*+,;=%-._~")
        if parts.query:
            target += '?' + quote(parts.query, safe="/:@!$&'()*+,;=%-._~?")
        response = client.get(target)
        if response.status_code in (301, 302, 308):
            base, href = urljoin(base, target), response.headers['Location']
            continue
        if response.status_code != 200:
            return response.status_code
        match = POST_TITLE.search(response.get_data(as_text=True))
        return html.unescape(match.group(1).strip()) if match else None
    return 'redirect loop'


def page(client, path):
    response = client.get(quote(path, safe="/:@!$&'()*+,;=-._~"))
    assert response.status_code == 200, path
    return response.get_data(as_text=True)


def card_links(page_html):
    """Map each post card's title to every post link inside that card."""
    cards = {}
    for article in re.findall(r'<article\b.*?</article>', page_html, re.S):
        title = html.unescape(re.search(r'aria-label="([^"]*)"', article).group(1))
        hrefs = (html.unescape(h) for h in HREF.findall(article))
        cards[title] = [h for h in hrefs if POST_PATH.match(h)]
    return cards


@POST_SETS
def test_feed_links_and_guids_open_their_post(client, origin, write_posts, posts):
    titles = write_posts(posts)
    feed = ElementTree.fromstring(client.get('/feed.xml').data)
    items = feed.findall('./channel/item')
    assert sorted(item.findtext('title') for item in items) == sorted(titles.values())
    for item in items:
        for tag in ('link', 'guid'):
            url = item.findtext(tag)
            assert URL_CHARS.fullmatch(url), url
            assert follow(client, url) == item.findtext('title'), (tag, url)


@POST_SETS
def test_sitemap_has_one_working_address_per_post(client, origin, write_posts, posts):
    titles = write_posts(posts)
    sitemap = ElementTree.fromstring(client.get('/sitemap.xml').data)
    locs = [loc.text for loc in sitemap.iterfind('{*}url/{*}loc')]
    post_locs = [loc for loc in locs if POST_PATH.match(loc)]
    for loc in post_locs:
        assert URL_CHARS.fullmatch(loc), loc
    assert sorted(follow(client, loc) for loc in post_locs) == sorted(titles.values())


@POST_SETS
@pytest.mark.parametrize('path', ['/', '/blog', '/blog/category/testing'])
def test_post_cards_link_to_their_post(client, write_posts, posts, path):
    titles = write_posts(posts)
    cards = card_links(page(client, path))
    assert cards and set(cards) <= set(titles.values())
    for title, hrefs in cards.items():
        assert len(hrefs) == 3, title
        for href in hrefs:
            assert follow(client, href) == title, href


@POST_SETS
def test_post_page_names_itself_and_its_neighbours(client, origin, write_posts, posts):
    titles = write_posts(posts)
    newest_first = list(titles)[::-1]
    for index, slug in enumerate(newest_first):
        body = page(client, f'/blog/{slug}')
        title = titles[slug]
        canonical = html.unescape(re.search(r'<link rel="canonical" href="([^"]*)"', body).group(1))
        og_url = html.unescape(re.search(r'<meta property="og:url" content="([^"]*)"', body).group(1))
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', body, re.S).group(1))
        for url in (canonical, og_url, ld['url'], ld['mainEntityOfPage']['@id']):
            assert URL_CHARS.fullmatch(url), url
            assert follow(client, url) == title, url

        neighbours = dict(re.findall(
            r'<a href="([^"]*)" class="block bg-white rounded-lg p-6.*?<h3[^>]*>(.*?)</h3>', body, re.S))
        expected = {titles[s] for s in newest_first[max(index - 1, 0):index + 2] if s != slug}
        assert {html.unescape(t) for t in neighbours.values()} == expected
        for href, neighbour_title in neighbours.items():
            assert follow(client, html.unescape(href)) == html.unescape(neighbour_title), href


@POST_SETS
def test_series_links_open_their_post(client, origin, write_posts, posts, monkeypatch):
    titles = write_posts(posts)
    order = list(titles)
    series = dict(site.BLOG_SERIES['astroai-building-for-trust'], post_slugs=order)
    monkeypatch.setattr(site, 'BLOG_SERIES', {'astroai-building-for-trust': series})

    body = page(client, '/blog/series/astroai-building-for-trust')
    listed = re.findall(r'<li>\s*<a href="([^"]*)".*?<h2[^>]*>(.*?)</h2>', body, re.S)
    assert [html.unescape(t) for _, t in listed] == [titles[s] for s in order]
    for href, title in listed:
        assert follow(client, html.unescape(href)) == html.unescape(title), href
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', body, re.S).group(1))
    for item in ld['mainEntity']['itemListElement']:
        assert URL_CHARS.fullmatch(item['url']), item['url']
        assert follow(client, item['url']) == item['name'], item['url']

    for part, slug in enumerate(order):
        nav = re.search(r'<nav [^>]*aria-label="AstroAI series navigation">.*?</nav>',
                        page(client, f'/blog/{slug}'), re.S).group(0)
        steps = dict((label, html.unescape(href)) for href, label in re.findall(
            r'<a href="([^"]*)"[^>]*>(← Part \d+|Part \d+ →)</a>', nav))
        if part > 0:
            assert follow(client, steps[f'← Part {part}']) == titles[order[part - 1]]
        if part < len(order) - 1:
            assert follow(client, steps[f'Part {part + 2} →']) == titles[order[part + 1]]


@POST_SETS
def test_slash_address_redirects_to_the_same_post(client, write_posts, posts):
    titles = write_posts(posts)
    for slug, title in titles.items():
        slash = quote(f'/blog/{slug}', safe="/-._~") + '/'
        response = client.get(slash + '?a=1')
        assert response.status_code == 301, slug
        assert response.headers['Location'].endswith('?a=1')
        assert follow(client, response.headers['Location'], base=ORIGIN + slash) == title, slug


def test_published_post_links_are_unchanged(client, origin):
    """The real posts use plain slugs, so their links stay byte for byte the same."""
    posts = site.load_blog_posts()
    assert posts and all(re.fullmatch(r'[a-z0-9-]+', p['slug']) for p in posts)
    expected = {f"{ORIGIN}/blog/{p['slug']}" for p in posts}

    feed = ElementTree.fromstring(client.get('/feed.xml').data)
    assert {item.findtext('link') for item in feed.findall('./channel/item')} == expected
    assert {item.findtext('guid') for item in feed.findall('./channel/item')} == expected

    sitemap = ElementTree.fromstring(client.get('/sitemap.xml').data)
    locs = {loc.text for loc in sitemap.iterfind('{*}url/{*}loc')}
    assert expected <= locs

    blog_hrefs = {h for hrefs in card_links(page(client, '/blog')).values() for h in hrefs}
    assert blog_hrefs == {f"/blog/{p['slug']}" for p in posts}
