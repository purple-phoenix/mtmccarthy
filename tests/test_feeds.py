import json
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import pytest

import app as site


ORIGIN = 'https://publication.example'
SITEMAP_NS = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}


@pytest.fixture
def blog_content(tmp_path, monkeypatch):
    blog_dir = tmp_path / 'content' / 'blog'
    drafts_dir = blog_dir.with_name('drafts')
    blog_dir.mkdir(parents=True)
    drafts_dir.mkdir()
    monkeypatch.setattr(site, 'BLOG_DIR', str(blog_dir))

    (blog_dir / 'alpha.md').write_text(
        '---\ntitle: Oldest post\ndate: 2024-05-01\ncategory: Notes\n---\n\nFirst post.\n',
        encoding='utf-8',
    )
    (blog_dir / 'middle.md').write_text(
        '---\ntitle: The "Fish" & Chips Guide\ndate: 2024-05-03\n'
        'category: Food & Drink\nexcerpt: A cook\'s notes on "Fish" & chips.\n'
        '---\n\nLatest post.\n',
        encoding='utf-8',
    )
    (blog_dir / 'zulu.md').write_text(
        '---\ntitle: Second post\ndate: 2024-05-02\ncategory: Notes\n---\n\nSecond post.\n',
        encoding='utf-8',
    )
    (drafts_dir / 'unpublished.md').write_text(
        '---\ntitle: Unpublished post\ndate: 2024-05-04\ncategory: Draft Only\n'
        '---\n\nDraft post.\n',
        encoding='utf-8',
    )


@pytest.fixture
def publication_origin(monkeypatch):
    monkeypatch.setattr(site, 'SITE_URL', ORIGIN)


def test_feed_contains_only_published_posts_newest_first(client, blog_content, publication_origin):
    response = client.get('/feed.xml')
    assert response.status_code == 200
    assert response.mimetype == 'application/rss+xml'
    root = ElementTree.fromstring(response.data)
    assert root.tag == 'rss'
    assert root.attrib['version'] == '2.0'

    items = root.findall('./channel/item')
    expected_links = [f'{ORIGIN}/blog/{slug}' for slug in ('middle', 'zulu', 'alpha')]
    assert [item.findtext('link') for item in items] == expected_links
    assert [item.findtext('guid') for item in items] == expected_links
    assert [item.findtext('pubDate') for item in items] == [
        'Fri, 03 May 2024 00:00:00 +0000',
        'Thu, 02 May 2024 00:00:00 +0000',
        'Wed, 01 May 2024 00:00:00 +0000',
    ]
    assert items[0].findtext('title') == 'The "Fish" & Chips Guide'
    assert items[0].findtext('description') == 'A cook\'s notes on "Fish" & chips.'
    xml = response.get_data(as_text=True)
    assert '"Fish"' not in xml
    assert "cook's" not in xml


def test_sitemap_lists_public_pages_once(client, blog_content, publication_origin, monkeypatch):
    monkeypatch.setitem(site.BLOG_SERIES, 'notes-series', {
        'title': 'Notes Series',
        'eyebrow': 'A {count_word}-part notes series',
        'description': 'Available synthetic series for sitemap coverage.',
        'post_slugs': ['alpha', 'zulu'],
    })

    response = client.get('/sitemap.xml')
    assert response.status_code == 200
    assert response.mimetype == 'application/xml'
    root = ElementTree.fromstring(response.data)
    assert root.tag == f'{{{SITEMAP_NS["s"]}}}urlset'

    locations = [url.findtext('s:loc', namespaces=SITEMAP_NS)
                 for url in root.findall('s:url', SITEMAP_NS)]
    assert all(location and location.startswith(f'{ORIGIN}/') for location in locations)
    counts = Counter(locations)
    assert not {location: count for location, count in counts.items() if count > 1}

    projects = json.loads(Path(site.PROJECTS_FILE).read_text(encoding='utf-8'))
    paths = [
        '/blog/alpha',
        '/blog/middle',
        '/blog/zulu',
        '/blog/category/food-drink',
        '/blog/category/notes',
        *(f'/study/{slug}' for slug in site.STUDY_TOOLS),
        '/blog/series/notes-series',
        *(f'/projects/{p["slug"]}' for p in projects if p.get('slug')),
    ]
    expected = {f'{ORIGIN}{path}' for path in paths}
    assert not expected.difference(counts)
    assert f'{ORIGIN}/blog/series/astroai-building-for-trust' not in counts
    assert f'{ORIGIN}/blog/unpublished' not in counts
    assert f'{ORIGIN}/blog/category/draft-only' not in counts


def test_robots_advertises_the_canonical_sitemap(client, publication_origin):
    response = client.get('/robots.txt')
    assert response.status_code == 200
    assert response.mimetype == 'text/plain'
    assert response.get_data(as_text=True) == (
        f'User-agent: *\nAllow: /\n\nSitemap: {ORIGIN}/sitemap.xml\n'
    )
