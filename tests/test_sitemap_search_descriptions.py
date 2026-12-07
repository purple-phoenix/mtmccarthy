"""Search description checks for every page listed in the sitemap."""

import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from test_page_metadata_fixes import HeadAndLinks


MAX_LENGTH = 160
# Ceilings keep existing long descriptions from growing while allowing shorter copy.
LEGACY_LENGTH_LIMITS = {
    '/blog/building-a-private-social-content-studio': 169,
    '/blog/building-astroai-for-trust-not-ai-slop': 168,
    '/blog/embedded-system-log-anomaly-detection': 192,
    '/blog/from-feature-output-to-user-value': 188,
    '/blog/math-self-study-roadmap': 202,
    '/blog/secretary-problem-hiring': 171,
    '/projects': 173,
    '/projects/astrology-insights': 250,
    '/projects/jtworldteacher': 244,
    '/projects/muse': 290,
    '/projects/thrive-beyond-coaching': 224,
}


def test_sitemap_search_descriptions_end_cleanly_and_fit_length_limits(client):
    assert all(limit > MAX_LENGTH for limit in LEGACY_LENGTH_LIMITS.values()), (
        'Remove any recorded ceiling at or below 160 characters so the default limit applies.'
    )
    sitemap = client.get('/sitemap.xml')
    assert sitemap.status_code == 200, 'Fix /sitemap.xml so it returns HTTP 200.'
    locations = ElementTree.fromstring(sitemap.data).findall('./{*}url/{*}loc')
    paths = {urlsplit(location.text).path or '/' for location in locations}
    assert paths, 'List public pages in /sitemap.xml so their search descriptions can be checked.'
    failures = []

    for path in sorted(paths):
        response = client.get(path)
        assert response.status_code == 200, f'{path}: Fix this sitemap page so it returns HTTP 200.'
        description = (HeadAndLinks(response.get_data(as_text=True)).meta.get('description') or '').strip()
        problems = []
        if not description:
            problems.append('The search description is missing.')
        elif not re.search(r"""(?<![.])[.!?]["'”’)\]]*$""", description):
            problems.append('The search description needs a full stop, question mark or exclamation mark at the end.')

        limit = LEGACY_LENGTH_LIMITS.get(path, MAX_LENGTH)
        if len(description) > limit:
            problems.append(f'The search description is {len(description)} characters (limit {limit}).')
        if problems:
            sentence = ('Use a whole sentence of 160 characters or fewer ending in a full stop, '
                        'question mark or exclamation mark.')
            if path.startswith('/blog/') and path.count('/') == 2:
                fix = f'Add or update a `search_description` line in the post’s front matter, or shorten the excerpt. {sentence}'
            elif path.startswith('/projects/'):
                fix = f'Add or update `search_description` in the project entry, or shorten its description. {sentence}'
            else:
                fix = f'Edit this page’s search description. {sentence}'
            failures.append(f'{path}: {" ".join(problems)} {fix}')

    for path in sorted(LEGACY_LENGTH_LIMITS.keys() - paths):
        failures.append(f'{path}: Remove the recorded ceiling for this page because it is outside the sitemap.')

    assert not failures, '\n' + '\n'.join(failures)
