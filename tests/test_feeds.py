import json
import os
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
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


def _write_feed_post(blog_dir, slug, *, title, date, excerpt, mtime):
    path = blog_dir / f'{slug}.md'
    path.write_text(
        f'---\ntitle: {title}\ndate: {date}\ncategory: Notes\nexcerpt: {excerpt}\n---\n\nBody.\n',
        encoding='utf-8',
    )
    os.utime(path, (mtime, mtime))
    return path


def _freeze_utc_now(monkeypatch, fixed_now):
    # Subclass datetime so app._parse_blog_post's datetime.strptime calls still work.
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.replace(tzinfo=None) if tz is None else fixed_now.astimezone(tz)

    monkeypatch.setattr(site, 'datetime', FixedDatetime)


def _get_feed(client):
    response = client.get('/feed.xml')
    assert response.status_code == 200
    assert response.mimetype == 'application/rss+xml'
    return response.data, ElementTree.fromstring(response.data)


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


def test_feed_last_build_date_stays_stable_when_content_is_unchanged(
        client, blog_dir, publication_origin, monkeypatch):
    _write_feed_post(blog_dir, 'alpha', title='Oldest', date='2024-05-01',
                     excerpt='Initial summary.', mtime=1_700_000_000)
    _write_feed_post(blog_dir, 'middle', title='Newest', date='2024-05-03',
                     excerpt='Latest summary.', mtime=1_700_000_000)

    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    baseline_xml, baseline_root = _get_feed(client)
    last_build = baseline_root.findtext('./channel/lastBuildDate')
    assert last_build == 'Fri, 03 May 2024 00:00:00 +0000'
    assert parsedate_to_datetime(last_build) == datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc)
    pub_dates = [item.findtext('pubDate') for item in baseline_root.findall('./channel/item')]
    assert pub_dates == [
        'Fri, 03 May 2024 00:00:00 +0000',
        'Wed, 01 May 2024 00:00:00 +0000',
    ]
    assert [parsedate_to_datetime(value) for value in pub_dates] == [
        datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc),
        datetime(2024, 5, 1, 0, 0, tzinfo=timezone.utc),
    ]

    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 5, 0, tzinfo=timezone.utc))
    later_xml, later_root = _get_feed(client)
    assert later_xml == baseline_xml
    later_last_build = later_root.findtext('./channel/lastBuildDate')
    assert later_last_build == last_build
    assert parsedate_to_datetime(later_last_build) == datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc)


def test_feed_last_build_date_ignores_older_post_excerpt_edits(
        client, blog_dir, publication_origin, monkeypatch):
    _write_feed_post(blog_dir, 'alpha', title='Oldest', date='2024-05-01',
                     excerpt='Initial summary.', mtime=1_700_000_000)
    _write_feed_post(blog_dir, 'middle', title='Newest', date='2024-05-03',
                     excerpt='Latest summary.', mtime=1_700_000_000)

    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    baseline_xml, baseline_root = _get_feed(client)
    baseline_last_build = baseline_root.findtext('./channel/lastBuildDate')
    assert baseline_last_build == 'Fri, 03 May 2024 00:00:00 +0000'
    baseline_items = baseline_root.findall('./channel/item')
    baseline_links = [item.findtext('link') for item in baseline_items]
    baseline_guids = [item.findtext('guid') for item in baseline_items]
    baseline_pub_dates = [item.findtext('pubDate') for item in baseline_items]

    _write_feed_post(blog_dir, 'alpha', title='Oldest', date='2024-05-01',
                     excerpt='Updated summary.', mtime=1_700_000_100)
    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 5, 0, tzinfo=timezone.utc))
    edited_xml, edited_root = _get_feed(client)
    assert edited_xml != baseline_xml

    edited_last_build = edited_root.findtext('./channel/lastBuildDate')
    assert edited_last_build == baseline_last_build
    assert parsedate_to_datetime(edited_last_build) == datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc)

    edited_items = edited_root.findall('./channel/item')
    assert [item.findtext('link') for item in edited_items] == baseline_links
    assert [item.findtext('guid') for item in edited_items] == baseline_guids
    assert [item.findtext('pubDate') for item in edited_items] == baseline_pub_dates
    assert [parsedate_to_datetime(item.findtext('pubDate')) for item in edited_items] == [
        datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc),
        datetime(2024, 5, 1, 0, 0, tzinfo=timezone.utc),
    ]
    assert edited_items[1].findtext('description') == 'Updated summary.'


def test_feed_last_build_date_advances_for_a_newly_published_post(
        client, blog_dir, publication_origin, monkeypatch):
    _write_feed_post(blog_dir, 'alpha', title='Oldest', date='2024-05-01',
                     excerpt='Initial summary.', mtime=1_700_000_000)
    _write_feed_post(blog_dir, 'middle', title='Newest', date='2024-05-03',
                     excerpt='Latest summary.', mtime=1_700_000_000)

    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    baseline_xml, baseline_root = _get_feed(client)
    assert parsedate_to_datetime(baseline_root.findtext('./channel/lastBuildDate')) == (
        datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc)
    )

    _write_feed_post(blog_dir, 'fresh', title='Fresh', date='2024-05-10',
                     excerpt='New post.', mtime=1_700_000_200)
    published_xml, published_root = _get_feed(client)
    assert published_xml != baseline_xml

    published_last_build = published_root.findtext('./channel/lastBuildDate')
    assert published_last_build == 'Fri, 10 May 2024 00:00:00 +0000'
    assert parsedate_to_datetime(published_last_build) == (
        datetime(2024, 5, 10, 0, 0, tzinfo=timezone.utc)
    )

    published_items = published_root.findall('./channel/item')
    expected_links = [f'{ORIGIN}/blog/{slug}' for slug in ('fresh', 'middle', 'alpha')]
    assert [item.findtext('link') for item in published_items] == expected_links
    assert [item.findtext('guid') for item in published_items] == expected_links
    pub_dates = [item.findtext('pubDate') for item in published_items]
    assert pub_dates == [
        'Fri, 10 May 2024 00:00:00 +0000',
        'Fri, 03 May 2024 00:00:00 +0000',
        'Wed, 01 May 2024 00:00:00 +0000',
    ]
    assert [parsedate_to_datetime(value) for value in pub_dates] == [
        datetime(2024, 5, 10, 0, 0, tzinfo=timezone.utc),
        datetime(2024, 5, 3, 0, 0, tzinfo=timezone.utc),
        datetime(2024, 5, 1, 0, 0, tzinfo=timezone.utc),
    ]


def test_empty_feed_last_build_date_uses_current_utc_time(
        client, blog_dir, publication_origin, monkeypatch):
    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    first_xml, first_root = _get_feed(client)
    assert first_root.findall('./channel/item') == []
    first_last_build = first_root.findtext('./channel/lastBuildDate')
    assert first_last_build == 'Thu, 10 Dec 2026 12:00:00 +0000'
    assert parsedate_to_datetime(first_last_build) == (
        datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    )

    _freeze_utc_now(monkeypatch, datetime(2026, 12, 10, 12, 0, 5, tzinfo=timezone.utc))
    second_xml, second_root = _get_feed(client)
    assert second_xml != first_xml
    assert second_root.findall('./channel/item') == []
    second_last_build = second_root.findtext('./channel/lastBuildDate')
    assert second_last_build == 'Thu, 10 Dec 2026 12:00:05 +0000'
    assert parsedate_to_datetime(second_last_build) == (
        datetime(2026, 12, 10, 12, 0, 5, tzinfo=timezone.utc)
    )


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
