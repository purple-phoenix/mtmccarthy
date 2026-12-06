"""Search description checks for every page listed in the sitemap."""

import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from test_page_metadata_fixes import HeadAndLinks


MAX_LENGTH = 160
# Existing descriptions that need a copy edit. Keep their ceilings current
# and remove each exception when its description reaches the site limit.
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
    assert all(limit > MAX_LENGTH for limit in LEGACY_LENGTH_LIMITS.values())
    sitemap = client.get('/sitemap.xml')
    assert sitemap.status_code == 200
    locations = ElementTree.fromstring(sitemap.data).findall('./{*}url/{*}loc')
    paths = {urlsplit(location.text).path or '/' for location in locations}
    assert paths, 'Expected public pages in the sitemap'
    failures = []

    for path in sorted(paths):
        response = client.get(path)
        assert response.status_code == 200, path
        description = HeadAndLinks(response.get_data(as_text=True)).meta.get('description')
        if not description or not description.strip():
            failures.append(f'{path}: missing search description')
            continue

        description = description.strip()
        if not re.search(r"""(?<![.])[.!?]["'”’)\]]*$""", description):
            failures.append(f'{path}: search description lacks terminal sentence punctuation')

        limit = LEGACY_LENGTH_LIMITS.get(path, MAX_LENGTH)
        if len(description) > limit:
            failures.append(f'{path}: {len(description)} characters (limit {limit})')
        elif path in LEGACY_LENGTH_LIMITS:
            if len(description) <= MAX_LENGTH:
                failures.append(f'{path}: remove the legacy exception now that the description fits')
            elif len(description) < limit:
                failures.append(f'{path}: lower the legacy length limit to {len(description)}')

    for path in sorted(LEGACY_LENGTH_LIMITS.keys() - paths):
        failures.append(f'{path}: remove the legacy exception for a page outside the sitemap')

    assert not failures, '\n' + '\n'.join(failures)
