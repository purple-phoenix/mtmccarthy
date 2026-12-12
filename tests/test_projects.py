"""Projects and case studies: content/projects.json validation and rendering."""
import copy
import html
import json
import re

import pytest

import app as site
from conftest import PROJECT_ROOT


def real_projects():
    return json.loads((PROJECT_ROOT / 'content' / 'projects.json').read_text(encoding='utf-8'))


def case_studies():
    return [p for p in real_projects() if p.get('case_study')]


def page_text(client, path):
    response = client.get(path)
    assert response.status_code == 200, path
    return html.unescape(response.get_data(as_text=True))


VALID_STUDY = {
    'slug': 'study',
    'title': 'A Study',
    'description': 'What it is.',
    'repo_visibility': 'private',
    'case_study': {
        'strengths': ['evaluation'],
        'summary': 'One line.',
        'problem': ['Why.'],
        'constraints': ['Limits.'],
        'built': ['What.'],
        'verification': ['How we know.'],
        'results': ['What happened.'],
        'metrics': [{'value': '3', 'label': 'things'}],
        'todos': ['A number only Matt has.'],
    },
}


@pytest.fixture
def projects_file(tmp_path, monkeypatch):
    """Point the app at a temporary projects.json holding the given entries."""
    def _write(entries):
        path = tmp_path / 'projects.json'
        path.write_text(json.dumps(entries), encoding='utf-8')
        monkeypatch.setattr(site, 'PROJECTS_FILE', str(path))
        return path
    return _write


def test_real_projects_json_has_case_studies():
    # load_projects() validates every entry and raises on the first problem.
    assert len([p for p in site.load_projects() if p.get('case_study')]) >= 1


def test_projects_page_lists_every_case_study_and_strength(client):
    text = page_text(client, '/projects')
    for label in site.CASE_STUDY_STRENGTHS.values():
        assert label in text
    for study in case_studies():
        assert study['title'] in text
        assert f'/projects/{study["slug"]}' in text


@pytest.mark.parametrize('slug', [p['slug'] for p in case_studies()])
def test_case_study_page_renders_every_section_without_todos_in_production(client, slug, monkeypatch):
    monkeypatch.setitem(site.app.config, 'DEBUG', False)
    study = next(p for p in case_studies() if p['slug'] == slug)
    text = page_text(client, f'/projects/{slug}')
    for heading in ('The problem', 'Constraints', 'What I built', "How it's verified", 'Results'):
        assert heading in text
    for metric in study['case_study'].get('metrics', []):
        assert metric['value'] in text
    assert 'data-todo' not in text
    assert 'TODO' not in text
    for todo in study['case_study'].get('todos', []):
        assert todo not in text


# Fragments of corrected claims. Refreshing a dated count in projects.json
# means updating its fragment here too.
@pytest.mark.parametrize(('slug', 'expected'), [
    ('jtworldteacher', (
        'May to November 2026',
        'documented eight-step process',
        'The RSS feed declares audio/mp4.',
        'pushes to main that change the site or workflow',
        '28 Python tests across the Spotify kit and cut-review scripts as of November 18, 2026',
        '45 / 85 commits with a Claude co-author trailer as of November 18, 2026',
        'After the episode PR merges',
        'All 24 published episodes had written show notes as of November 18, 2026.',
    )),
    ('muse', (
        'More than 150 unit test methods',
        'four commits with Claude co-author trailers',
        '22 files and 1,615 inserted lines',
    )),
    ('astroai-at-most-once-publishing', (
        'test_final_publish_approval.py (44), and test_social_package_approval.py (60)',
        '142 test methods across the three publish-safety suites as of November 18, 2026',
    )),
    ('astroai-review-evidence', (
        '31 browser test files',
        '70 test methods',
        '3,516 unit and integration tests passed in CI as of November 18, 2026',
        '69 offline browser end-to-end tests passed in CI as of November 18, 2026',
        '156 / 527 commits on main with a Claude co-author trailer as of November 18, 2026',
    )),
    ('astroai-chart-engine-cutover', (
        '12 of 13 charts compared against direct Swiss Ephemeris calls',
        '13 compared element by element, 2 DST inputs rejected by design',
        'checks the planets of the two baseline charts against NASA JPL Horizons',
        'For the two baseline charts, the Ascendant, MC, and all 12 house cusps',
        'house cusp difference vs direct Swiss Ephemeris (two baseline charts)',
    )),
    ('thrive-beyond-coaching', (
        'four fixed prices at launch',
        'The 12-week monthly checkout creates a subscription tagged for three installment payments.',
        'As of November 16, 2026, the catalog has grown to six fixed prices across four paid offerings',
    )),
])
def test_corrected_case_study_claims_are_visible(client, slug, expected):
    response = client.get(f'/projects/{slug}')
    assert response.status_code == 200
    markup = re.sub(r'<[^>]+>', ' ', response.get_data(as_text=True))
    text = ' '.join(html.unescape(markup).split())
    for claim in expected:
        assert claim in text


@pytest.mark.parametrize(('slug', 'obsolete'), [
    ('jtworldteacher', ('Six earlier episodes', 'add-episode', 'single skill run')),
    ('astroai-at-most-once-publishing', ('128 tests',)),
    ('astroai-chart-engine-cutover', ('13 of the 15 edge-case charts',
                                      'against NASA JPL Horizons and independent ephemeris calls')),
    ('thrive-beyond-coaching', ('six fixed-price offerings',)),
])
def test_case_study_omits_obsolete_claims(client, slug, obsolete):
    text = page_text(client, f'/projects/{slug}')
    for claim in obsolete:
        assert claim not in text


@pytest.mark.parametrize('slug', [p['slug'] for p in real_projects()
                                  if p.get('repo_visibility') in ('private', 'local')])
def test_unpublished_repos_are_never_linked(client, slug):
    project = next(p for p in real_projects() if p['slug'] == slug)
    assert 'github_url' not in project
    assert 'github.com' not in page_text(client, f'/projects/{slug}').split('<footer', 1)[0]


def test_todos_render_in_debug_mode(client, projects_file, monkeypatch):
    monkeypatch.setitem(site.app.config, 'DEBUG', True)
    projects_file([VALID_STUDY])
    text = page_text(client, '/projects/study')
    assert 'data-todo' in text
    assert 'TODO: A number only Matt has.' in text


def test_case_study_without_todos_has_no_todo_box(client, projects_file, monkeypatch):
    monkeypatch.setitem(site.app.config, 'DEBUG', True)
    study = copy.deepcopy(VALID_STUDY)
    del study['case_study']['todos']
    projects_file([study])
    assert 'data-todo' not in page_text(client, '/projects/study')


@pytest.mark.parametrize('mutate, message', [
    (lambda p: p.update(github_url='https://github.com/x/y'), 'github_url'),
    (lambda p: p['case_study'].pop('verification'), 'case_study.verification'),
    (lambda p: p['case_study'].update(results=[]), 'case_study.results'),
    (lambda p: p['case_study'].update(strengths=['vibes']), 'strengths'),
    (lambda p: p['case_study'].update(summary=' '), 'summary'),
    (lambda p: p['case_study'].update(metrics=[{'value': '1'}]), 'metrics'),
    (lambda p: p.pop('repo_visibility'), 'repo_visibility'),
    (lambda p: p.update(repo_visibility='secret'), 'repo_visibility'),
    (lambda p: p.update(related=['missing']), 'related'),
    (lambda p: p['case_study'].update(related=[]), 'top level'),
])
def test_invalid_case_study_fails_loudly(projects_file, mutate, message):
    study = copy.deepcopy(VALID_STUDY)
    mutate(study)
    projects_file([study])
    with pytest.raises(ValueError, match=message):
        site.load_projects()


def test_public_repo_may_be_linked(client, projects_file):
    study = copy.deepcopy(VALID_STUDY)
    study.update(repo_visibility='public', github_url='https://github.com/x/y')
    projects_file([study])
    assert 'https://github.com/x/y' in page_text(client, '/projects/study')


def test_related_projects_render(client, projects_file):
    other = copy.deepcopy(VALID_STUDY)
    other.update(slug='other', title='Other Study')
    study = copy.deepcopy(VALID_STUDY)
    study['related'] = ['other']
    projects_file([study, other])
    text = page_text(client, '/projects/study')
    assert 'Related case studies' in text
    assert '/projects/other' in text


def _extract_links(fragment):
    """Return a list of dicts with href, aria_label, and text for each <a> in fragment."""
    from html.parser import HTMLParser

    class LinkCollector(HTMLParser):
        def __init__(self):
            super().__init__()
            self.links = []
            self._current = None

        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                attr_map = dict(attrs)
                self._current = {
                    'href': attr_map.get('href', ''),
                    'aria_label': attr_map.get('aria-label', ''),
                    'aria_hidden': attr_map.get('aria-hidden') == 'true',
                    'tabindex': attr_map.get('tabindex'),
                    'banner_link': 'data-card-banner-link' in attr_map,
                    'parts': [],
                    'has_img': False,
                }
            elif tag == 'img' and self._current is not None:
                self._current['has_img'] = True

        def handle_data(self, data):
            if self._current is not None:
                self._current['parts'].append(data)

        def handle_endtag(self, tag):
            if tag == 'a' and self._current is not None:
                text = ' '.join(''.join(self._current['parts']).split())
                self.links.append({
                    'href': self._current['href'],
                    'aria_label': self._current['aria_label'],
                    'aria_hidden': self._current['aria_hidden'],
                    'tabindex': self._current['tabindex'],
                    'banner_link': self._current['banner_link'],
                    'text': text,
                    'has_img': self._current['has_img'],
                })
                self._current = None

    parser = LinkCollector()
    parser.feed(fragment)
    return parser.links


def test_featured_non_case_study_project_keeps_one_named_detail_link(client, projects_file):
    projects_file([{
        'slug': 'sample-tool',
        'title': 'Sample Tool',
        'description': 'A featured project without a case study or image.',
        'tags': ['Python'],
        'featured': True,
        'demo_url': 'https://example.com/sample-tool',
    }])

    body = client.get('/').get_data(as_text=True)
    featured_section = body.split('<!-- Featured Projects -->', 1)[1].split('<!-- Latest Blog Posts -->', 1)[0]
    links = _extract_links(featured_section)
    detail_links = [link for link in links if link['href'] == '/projects/sample-tool']
    demo_links = [link for link in links if link['href'] == 'https://example.com/sample-tool']

    assert len(detail_links) == 1
    assert detail_links[0]['text']
    assert detail_links[0]['aria_label'].startswith(detail_links[0]['text'])
    assert 'Sample Tool' in detail_links[0]['aria_label']
    assert len(demo_links) == 1
    assert demo_links[0]['aria_label'] == 'Live site: Sample Tool'


def test_project_cards_expose_each_destination_once_with_project_names(client):
    home_html = client.get('/').get_data(as_text=True)
    featured_section = home_html.split('<!-- Featured Projects -->', 1)[1].split('<!-- Latest Blog Posts -->', 1)[0]
    all_home_card_links = [
        link for link in _extract_links(featured_section)
        if link['href'] != '/projects'
    ]
    home_exposed_links = [link for link in all_home_card_links if not link['aria_hidden']]
    home_banner_links = [link for link in all_home_card_links if link['aria_hidden']]
    featured_projects = [p for p in real_projects() if p.get('featured')]

    assert len(home_exposed_links) == sum(
        1 + bool(p.get('github_url')) + bool(p.get('demo_url')) + bool(p.get('paper_url'))
        for p in featured_projects
    )
    assert all(link['tabindex'] != '-1' and not link['has_img'] for link in home_exposed_links)
    assert [link['href'] for link in home_banner_links] == [
        f"/projects/{p['slug']}" for p in featured_projects if p.get('image_url')
    ]
    assert all(
        link['tabindex'] == '-1' and link['banner_link'] and link['has_img']
        for link in home_banner_links
    )
    for project in featured_projects:
        detail = [l for l in home_exposed_links if l['href'] == f"/projects/{project['slug']}"]
        assert len(detail) == 1
        prefix = 'Case study' if project.get('case_study') else 'Project details'
        assert detail[0]['aria_label'] == f"{prefix}: {project['title']}"

    projects_html = client.get('/projects').get_data(as_text=True)
    case_studies_section = projects_html.split('<!-- Case Studies -->', 1)[1].split('<!-- Other Projects -->', 1)[0]
    other_section = projects_html.split('<!-- Other Projects -->', 1)[1].split('<!-- CTA Section -->', 1)[0]

    cs_links = _extract_links(case_studies_section)
    assert all(not link['aria_hidden'] and link['tabindex'] != '-1' for link in cs_links)
    for study in case_studies():
        detail = [l for l in cs_links if l['href'] == f"/projects/{study['slug']}"]
        assert len(detail) == 1
        assert detail[0]['aria_label'] == f"Read the case study: {study['title']}"

    all_other_links = _extract_links(other_section)
    other_exposed_links = [link for link in all_other_links if not link['aria_hidden']]
    other_banner_links = [link for link in all_other_links if link['aria_hidden']]
    other_projects = [p for p in real_projects() if not p.get('case_study')]

    assert all(link['tabindex'] != '-1' and not link['has_img'] for link in other_exposed_links)
    assert [link['href'] for link in other_banner_links] == [
        f"/projects/{p['slug']}" for p in other_projects if p.get('image_url')
    ]
    assert all(
        link['tabindex'] == '-1' and link['banner_link'] and link['has_img']
        for link in other_banner_links
    )
    for project in other_projects:
        detail = [l for l in other_exposed_links if l['href'] == f"/projects/{project['slug']}"]
        assert len(detail) == 1
        assert detail[0]['text'] == project['title']
