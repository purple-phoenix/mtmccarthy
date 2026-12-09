"""Browser smoke tests: key pages render without console errors.

External CDN requests (Tailwind, Font Awesome, Google Fonts) are stubbed
with empty responses so the suite is fast, deterministic, and offline;
the assertions check DOM structure and that inline scripts ran cleanly,
not pixel-perfect styling.
"""
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

STUB_CONTENT_TYPES = {
    'stylesheet': 'text/css',
    'script': 'application/javascript',
    'font': 'font/woff2',
    'image': 'image/png',
}


def first_post_slug():
    posts = sorted((PROJECT_ROOT / 'content' / 'blog').glob('*.md'))
    assert posts, 'expected posts in content/blog'
    return posts[0].stem


def first_case_study_slug():
    projects = json.loads((PROJECT_ROOT / 'content' / 'projects.json').read_text(encoding='utf-8'))
    slugs = [p['slug'] for p in projects if p.get('case_study')]
    assert slugs, 'expected case studies in content/projects.json'
    return slugs[0]


def smoke_paths():
    return ['/', '/blog', f'/blog/{first_post_slug()}', '/resume', '/projects',
            f'/projects/{first_case_study_slug()}']


ASTROAI_SERIES_PATH = '/blog/series/astroai-building-for-trust'
ASTROAI_POST_PATHS = [
    '/blog/building-astroai-for-trust-not-ai-slop',
    '/blog/review-system-that-proves-what-shipped',
    '/blog/building-a-private-social-content-studio',
    '/blog/valuing-software-before-traction-is-proven',
    '/blog/from-feature-output-to-user-value',
]


@pytest.fixture
def offline_page(page, app_server):
    """A page that stubs all non-local requests and records console errors."""
    errors = []
    page.on('console',
            lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    page.on('pageerror', lambda exc: errors.append(str(exc)))

    def handle(route):
        if route.request.url.startswith(app_server):
            route.continue_()
        else:
            content_type = STUB_CONTENT_TYPES.get(
                route.request.resource_type, 'text/plain')
            route.fulfill(status=200, content_type=content_type, body='')

    page.route('**/*', handle)
    return page, errors


@pytest.mark.parametrize('path', smoke_paths())
def test_page_renders_without_console_errors(offline_page, app_server, path):
    page, errors = offline_page

    response = page.goto(app_server + path, wait_until='load')

    assert response.status == 200
    assert page.title(), f'{path} has an empty <title>'
    # Layout basics: nav, main content, and footer are all present and non-empty.
    assert page.locator('nav').first.is_visible()
    assert page.evaluate("document.querySelector('main').innerText.trim().length") > 0
    assert page.locator('footer').first.is_visible()
    assert page.evaluate('document.body.scrollHeight') > 400
    # The footer year is set by inline JS, so this proves scripts executed.
    assert page.locator('#footer-year').inner_text().isdigit()
    assert errors == [], f'console errors on {path}: {errors}'


@pytest.mark.parametrize('width', [390, 1280])
@pytest.mark.parametrize('path', [ASTROAI_SERIES_PATH, *ASTROAI_POST_PATHS])
def test_astroai_series_is_readable_without_horizontal_overflow(
        offline_page, app_server, path, width):
    page, errors = offline_page
    page.set_viewport_size({'width': width, 'height': 800})

    response = page.goto(app_server + path, wait_until='load')

    assert response.status == 200
    assert page.locator('h1').count() == 1
    assert page.locator('h1').is_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    assert errors == []


@pytest.mark.parametrize('width', [390, 1280])
def test_series_hub_first_article_is_keyboard_navigable(
        offline_page, app_server, width):
    page, errors = offline_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(app_server + ASTROAI_SERIES_PATH, wait_until='load')
    first_article = page.locator('ol[aria-label="AstroAI series articles"] a').first

    first_article.focus()
    assert first_article.evaluate('(element) => document.activeElement === element')
    page.keyboard.press('Enter')
    page.wait_for_url(f'**{ASTROAI_POST_PATHS[0]}')

    assert page.locator('h1').inner_text() == 'Building AstroAI for Trust, Not AI Slop'
    assert errors == []


def enter_study_answer(exercise, field, answer):
    if field.get_attribute('type') == 'radio':
        name = field.get_attribute('name')
        exercise.locator(f'input[name="{name}"][value="{answer}"]').check()
    elif field.evaluate('(element) => element.tagName') == 'SELECT':
        field.select_option(answer)
    else:
        field.fill(answer)


def wrong_study_answer(exercise, field, key):
    if field.get_attribute('type') == 'radio':
        name = field.get_attribute('name')
        choices = exercise.locator(f'input[name="{name}"]').all()
    elif field.evaluate('(element) => element.tagName') == 'SELECT':
        choices = field.locator('option').all()
    elif field.get_attribute('type') == 'number':
        return str(int(key) + 1)
    else:
        return '9,(9,9)'
    return next(value for choice in choices if (value := choice.get_attribute('value')) and value != key)


@pytest.mark.parametrize(('slug', 'count'), [
    ('constraint-satisfaction', 3),
    ('bayesian-networks', 3),
    ('bayes-nash-equilibrium', 3),
    ('first-order-logic', 4),
])
def test_study_tool_checks_answers_without_external_requests(page, app_server, slug, count):
    errors = []
    external_requests = []
    page.on('console',
            lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    page.on('pageerror', lambda exc: errors.append(str(exc)))

    def keep_requests_local(route):
        if route.request.url.startswith(app_server + '/'):
            route.continue_()
        else:
            external_requests.append(route.request.url)
            route.abort()

    page.route('**/*', keep_requests_local)
    response = page.goto(f'{app_server}/study/{slug}', wait_until='load')
    assert response.status == 200

    exercises = page.locator('form.exercise').all()
    assert len(exercises) == count
    for exercise in exercises:
        fields = exercise.locator('[data-answer]').all()
        for field in fields:
            enter_study_answer(exercise, field, field.get_attribute('data-answer'))

        button = exercise.get_by_role('button')
        feedback = exercise.get_by_role('status')
        heading = exercise.get_by_role('heading').inner_text()
        button.click()
        assert feedback.is_visible(), heading
        assert feedback.inner_text().startswith('Correct.'), heading
        assert 'correct' in feedback.get_attribute('class').split(), heading

        field = fields[0]
        wrong = wrong_study_answer(exercise, field, field.get_attribute('data-answer'))
        enter_study_answer(exercise, field, wrong)
        button.click()
        assert feedback.inner_text().startswith('Not quite.'), heading
        assert 'incorrect' in feedback.get_attribute('class').split(), heading

    assert external_requests == []
    assert errors == []


def test_study_count_accepts_equivalent_numbers(offline_page, app_server):
    page, errors = offline_page
    page.goto(f'{app_server}/study/bayesian-networks')
    exercise = page.locator('form.exercise').first
    field = exercise.get_by_label('Minimum number of parameters')
    button = exercise.get_by_role('button')
    feedback = exercise.get_by_role('status')

    for answer in ('024', '24.0', '24.00', '2.4e1', '24e0', '2.4E1'):
        field.fill(answer)
        button.click()
        assert feedback.inner_text().startswith('Correct.'), answer

    for answer in ('+24', ' 24 ', '24.'):
        field.fill('')
        field.press_sequentially(answer)
        button.click()
        assert feedback.inner_text().startswith('Correct.'), answer

    for answer in ('25', '0', '24.000000000000001'):
        field.fill(answer)
        button.click()
        assert feedback.inner_text().startswith('Not quite.'), answer
    assert errors == []


def test_study_count_replaces_stale_feedback_on_resubmit(offline_page, app_server):
    page, errors = offline_page
    page.goto(f'{app_server}/study/bayesian-networks')
    exercise = page.locator('form.exercise').first
    field = exercise.get_by_label('Minimum number of parameters')
    button = exercise.get_by_role('button')
    feedback = exercise.get_by_role('status')

    for answer, type_answer, verdict in (
        ('24.5', False, 'Check the number.'),
        ('-1', False, 'Check the number.'),
        ('-24', False, 'Check the number.'),
        ('e', True, 'Check the number.'),
        ('24-', True, 'Check the number.'),
        ('2+3+3+4+4+8', True, 'Check the number.'),
        ('', False, 'Finish every field first.'),
        ('   ', True, 'Finish every field first.'),
    ):
        field.fill('24')
        button.click()
        assert feedback.inner_text().startswith('Correct.')

        if type_answer:
            field.fill('')
            field.press_sequentially(answer)
        else:
            field.fill(answer)
        button.click()
        assert feedback.inner_text().startswith(verdict), answer
        assert 'independent parameters' not in feedback.inner_text()

    field.fill('24')
    button.click()
    assert feedback.inner_text().startswith('Correct.')
    assert errors == []


def test_study_matrix_accepts_equivalent_tuples(offline_page, app_server):
    page, errors = offline_page
    page.goto(f'{app_server}/study/bayes-nash-equilibrium')
    exercise = page.locator('form.exercise').first
    cells = exercise.locator('.matrix-input').all()
    button = exercise.get_by_role('button')
    feedback = exercise.get_by_role('status')
    for cell, answer in zip(cells, (
        '3, (2, 0)', '2, (2, 3)', '2, (1, 0)', '1, (1, 3)',
        '0, (0, 2)', '1, (0, 1)', '1, (3, 2)', '2, (3, 1)',
    )):
        cell.fill(answer)
    button.click()
    assert feedback.inner_text().startswith('Correct.')

    for answer in (
        '(3, (2, 0))', '3, [2, 0]', '[3, (2, 0)]', '  3 , ( 2 , 0 )  ',
        '3.0, (2, 0)', '3.0, (2.0, 0.0)', '6/2, (2, 0)', '+3, (2, 0)',
        '03, (2, 0)', '(+6 / 2, [4/2, -0])',
    ):
        cells[0].fill(answer)
        button.click()
        assert feedback.inner_text().startswith('Correct.'), answer

    for answer in (
        '2,(2,0)', '3,(0,2)', '3,(2,1)', '5/2,(2,0)', '3.00000000000000001,(2,0)',
    ):
        cells[0].fill(answer)
        button.click()
        assert feedback.inner_text().startswith('Not quite.'), answer
    assert errors == []


def test_study_matrix_replaces_grade_for_blank_or_malformed_cells(offline_page, app_server):
    page, errors = offline_page
    page.goto(f'{app_server}/study/bayes-nash-equilibrium')
    exercise = page.locator('form.exercise').first
    cells = exercise.locator('.matrix-input').all()
    button = exercise.get_by_role('button')
    feedback = exercise.get_by_role('status')
    for cell in cells:
        cell.fill(cell.get_attribute('data-answer'))
    button.click()
    assert feedback.inner_text().startswith('Correct.')

    for answer in ('   ', ''):
        cells[0].fill(answer)
        button.click()
        assert feedback.inner_text() == 'Finish every field first. Your work has not been graded yet.'

    for answer in (
        '(2, 0), 3', '[3, (2, 0))', '3, (2, 0]', '3, 2, 0',
        '3; (2, 0)', '3 / (2, 0)', '3: (2, 0)', '3 (2, 0)',
        '3·,(2,0)', '3,(2,0) extra', '6/0,(2,0)', '0x3,(2,0)',
        '3,(2 e0,0)', '3,(2,)',
    ):
        cells[0].fill(answer)
        button.click()
        assert feedback.inner_text().startswith('Check the format.'), answer
        assert 'Average only' not in feedback.inner_text()

    cells[0].fill('3,(2,0)')
    button.click()
    assert feedback.inner_text().startswith('Correct.')
    assert errors == []


def test_study_feedback_displays_full_comparison(offline_page, app_server):
    page, errors = offline_page
    page.goto(f'{app_server}/study/constraint-satisfaction')
    exercise = page.locator('form.exercise').first
    button = exercise.get_by_role('button')
    feedback = exercise.get_by_role('status')
    button.click()
    assert feedback.inner_text().startswith('Finish every field first.')

    for answer, verdict in (('a', 'Not quite.'), ('c', 'Correct.'), ('b', 'Not quite.')):
        exercise.locator(f'input[value="{answer}"]').check()
        button.click()
        assert feedback.inner_text() == (
            f'{verdict} AC-3 removes 3 from A and 1 from B for A<B; '
            'it removes 3 from B and 1 from C for B<C. Rechecking affected arcs then leaves '
            'A={1}, B={2}, C={3}. Every domain is a singleton, so no search remains.'
        )
    assert errors == []
