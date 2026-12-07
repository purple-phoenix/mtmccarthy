"""Discovery, metadata, ordering, and publication-safety checks for AstroAI series."""
import json
from pathlib import Path

import pytest

import app as site


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERIES_SLUG = 'astroai-building-for-trust'
SERIES_PATH = f'/blog/series/{SERIES_SLUG}'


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
