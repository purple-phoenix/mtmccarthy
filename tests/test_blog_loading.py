"""Blog post loading, front-matter parsing, and the mtime-based cache."""
import os
from pathlib import Path

import pytest

import app as site


def _set_mtime(path, epoch):
    os.utime(path, (epoch, epoch))


def test_parses_front_matter_and_markdown(make_post):
    make_post('first-post', title='First Post', date='2024-05-01',
              image_url='/static/images/profile.jpg',
              body='Intro paragraph.\n\nSome **bold** text.')

    posts = site.load_blog_posts()

    assert len(posts) == 1
    post = posts[0]
    assert post['slug'] == 'first-post'
    assert post['title'] == 'First Post'
    assert post['category'] == 'Testing'
    assert post['excerpt'] == 'An excerpt'
    assert post['image_url'] == '/static/images/profile.jpg'
    assert (post['date'].year, post['date'].month, post['date'].day) == (2024, 5, 1)
    assert '<strong>bold</strong>' in post['body']


@pytest.mark.parametrize(('value', 'expected'), [
    (r'"A Bloom filter answers \"have I seen this before?\"."',
     'A Bloom filter answers "have I seen this before?".'),
    (r'"Paths: C:\\temp\\notes"', r'Paths: C:\temp\notes'),
    ("'Here''s the question: why?'", "Here's the question: why?"),
    (r'"The last word is \"yes\""', 'The last word is "yes"'),
    ("""'"yes"'""", '"yes"'),
    ('An unquoted value ending in a "quote"', 'An unquoted value ending in a "quote"'),
])
def test_parses_front_matter_quotes(make_post, value, expected):
    make_post('quoted-post', extra_front_matter=(f'subtitle: {value}',))

    assert site.load_blog_posts()[0]['subtitle'] == expected


def test_posts_sorted_newest_first(make_post):
    make_post('older', title='Older', date='2023-01-15')
    make_post('newest', title='Newest', date='2025-12-31')
    make_post('middle', title='Middle', date='2024-06-01')

    slugs = [p['slug'] for p in site.load_blog_posts()]

    assert slugs == ['newest', 'middle', 'older']


def test_posts_with_tied_dates_sort_by_slug(make_post, monkeypatch):
    paths = [
        str(make_post('zebra', date='2024-05-01')),
        str(make_post('older', date='2023-12-31')),
        str(make_post('apple', date='2024-05-01')),
        str(make_post('newer', date='2024-05-02')),
    ]
    monkeypatch.setattr(site.glob, 'glob', lambda pattern: paths)
    first_order = [post['slug'] for post in site.load_blog_posts()]

    paths.reverse()
    reversed_order = [post['slug'] for post in site.load_blog_posts()]

    assert first_order == reversed_order == ['newer', 'apple', 'zebra', 'older']


@pytest.fixture(params=[
    pytest.param(None, id='missing'),
    pytest.param('', id='blank'),
    pytest.param('2024-5-1', id='unpadded'),
    pytest.param('December 1, 2026', id='written-out'),
    pytest.param('2026/12/01', id='slashes'),
    pytest.param('2024-02-30', id='impossible'),
])
def bad_date_post(blog_dir, request):
    path = blog_dir / 'invalid-date.md'
    date = request.param
    date_line = '' if date is None else f'date: "{date}"\n'
    path.write_text(f'---\ntitle: "Invalid Date"\n{date_line}---\n\nPost body.\n',
                    encoding='utf-8')
    return path, '(missing)' if date is None else repr(date)


def test_invalid_post_date_names_the_file(bad_date_post):
    path, bad_value = bad_date_post
    with pytest.raises(ValueError, match=r'invalid-date\.md: date .*YYYY-MM-DD') as error:
        site._parse_blog_post(path)
    assert str(error.value).endswith(f'got {bad_value}')


def test_invalid_post_date_is_skipped_without_breaking_routes(
        client, make_post, bad_date_post, caplog):
    path, bad_value = bad_date_post
    make_post('valid-date')

    for route in ('/', '/blog', '/blog/valid-date', '/feed.xml', '/sitemap.xml'):
        response = client.get(route)
        assert response.status_code == 200
        assert b'/blog/valid-date' in response.data
        assert b'/blog/invalid-date' not in response.data
    assert client.get('/blog/invalid-date').status_code == 404

    warnings = [record.getMessage() for record in caplog.records
                if record.levelname == 'WARNING' and str(path) in record.getMessage()]
    assert len(warnings) == 1
    assert warnings[0].endswith(f'got {bad_value}')


def test_valid_future_date_is_published(client, make_post):
    make_post('future-date', date='9999-01-01')

    response = client.get('/blog')
    assert response.status_code == 200
    assert b'/blog/future-date' in response.data


def test_all_blog_files_have_required_front_matter():
    paths = sorted(Path(site.BLOG_DIR).glob('*.md'))
    assert paths, 'No Markdown files found in the blog directory'
    for path in paths:
        post = site._parse_blog_post(path)
        assert post is not None, f'{path}: missing front matter'
        missing = [field for field in ('title', 'category', 'excerpt', 'read_time')
                   if not post.get(field, '').strip()]
        assert not missing, f'{path}: missing {", ".join(missing)}'


def test_file_without_front_matter_is_skipped(blog_dir, make_post):
    (blog_dir / 'no-front-matter.md').write_text('Just plain markdown, no fences.\n',
                                                 encoding='utf-8')
    (blog_dir / 'unclosed-front-matter.md').write_text('---\ntitle: "Broken"\n',
                                                       encoding='utf-8')
    make_post('valid-post')

    slugs = [p['slug'] for p in site.load_blog_posts()]

    assert slugs == ['valid-post']


def test_missing_blog_dir_returns_empty_list(monkeypatch, tmp_path):
    monkeypatch.setattr(site, 'BLOG_DIR', str(tmp_path / 'does-not-exist'))
    assert site.load_blog_posts() == []


def test_cache_hit_skips_reparse(make_post, monkeypatch):
    path = make_post('cached-post')
    _set_mtime(path, 1_700_000_000)

    calls = []
    original = site._parse_blog_post

    def counting_parse(file_path):
        calls.append(file_path)
        return original(file_path)

    monkeypatch.setattr(site, '_parse_blog_post', counting_parse)

    site.load_blog_posts()
    site.load_blog_posts()

    assert len(calls) == 1


def test_mtime_change_invalidates_cache(make_post):
    path = make_post('edited-post', title='Before Edit')
    _set_mtime(path, 1_700_000_000)
    assert site.load_blog_posts()[0]['title'] == 'Before Edit'

    make_post('edited-post', title='After Edit')
    _set_mtime(path, 1_700_000_100)

    assert site.load_blog_posts()[0]['title'] == 'After Edit'


def test_invalid_post_is_negatively_cached(blog_dir, monkeypatch):
    path = blog_dir / 'invalid.md'
    path.write_text('no front matter here\n', encoding='utf-8')
    _set_mtime(path, 1_700_000_000)

    calls = []
    original = site._parse_blog_post

    def counting_parse(file_path):
        calls.append(file_path)
        return original(file_path)

    monkeypatch.setattr(site, '_parse_blog_post', counting_parse)

    assert site.load_blog_posts() == []
    assert site.load_blog_posts() == []
    assert len(calls) == 1
