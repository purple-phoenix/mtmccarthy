"""Run axe on the initial rendered state of every sitemap page."""

from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

AXE_SCRIPT = Path(__file__).resolve().parents[2] / 'node_modules/axe-core/axe.min.js'
ORIGIN = 'http://site.test'
BLOCKING_IMPACTS = {'serious', 'critical'}

# Each exception applies to one page, rule and set of generated elements.
# Changes to the visualization scripts are outside this template/CSS audit.
SECRETARY_EXCEPTIONS = {
    # The renderer colors the phase label, best marker and selected bar.
    'color-contrast': '#secretary-problem-viz :is([data-phase="select"] > span, '
                      '.text-yellow-600, [data-status="selected"] > .candidate-bar)',
    # The renderer creates a scrollable candidate grid without a tab stop.
    'scrollable-region-focusable': '#secretary-problem-viz .candidates-grid',
}
EXCEPTIONS = {
    '/blog/bloom-filters-probabilistic-membership': {
        # The renderer sets inline colors on action buttons, bit indices, stats and the empty hint.
        'color-contrast': '#bloom-filter-viz :is(button[style*="background: rgb(99, 102, 241)"], '
                          'button[style*="background: rgb(59, 130, 246)"], '
                          'button[style*="background: rgb(139, 92, 246)"], '
                          'button[style*="background: rgb(245, 158, 11)"], '
                          'span[style*="font-size: 8px"][style*="opacity: 0.6"], '
                          'strong[style="color:#6366f1;"], div[style="font-size:13px;color:#9ca3af;"])',
    },
    '/blog/max-flow-exam-scheduling': {
        # The renderer sets inline colors on the traversal buttons, solver button and empty hint.
        'color-contrast': '#exam-scheduling-viz button[style*="background: rgb(99, 102, 241)"], '
                          '#exam-scheduling-viz button[style*="background: rgb(59, 130, 246)"], '
                          '#exam-scheduling-builder button[style*="background: rgb(99, 102, 241)"], '
                          '#exam-scheduling-builder div[style*="color: rgb(156, 163, 175)"]',
        # The three generated sliders have visible captions without programmatic labels.
        'label': '#exam-scheduling-builder input[type="range"][min="1"]:is([max="8"], [max="4"])',
    },
    '/blog/max-flow-ford-fulkerson': {
        # The renderer sets inline colors on the step and run buttons and maximum-flow value.
        'color-contrast': '#max-flow-viz :is(button[style*="background: rgb(99, 102, 241)"], '
                          'button[style*="background: rgb(59, 130, 246)"], span[style="color:#10b981;"])',
    },
    '/blog/min-cut-max-flow-theorem': {
        # The renderer sets inline colors on the run button and initial hint.
        'color-contrast': '#min-cut-viz :is(button[style*="background: rgb(59, 130, 246)"], '
                          'div[style*="color: rgb(156, 163, 175)"])',
    },
    '/blog/secretary-problem-hiring': SECRETARY_EXCEPTIONS,
    '/blog/secretary-problem-interview': SECRETARY_EXCEPTIONS,
    '/blog/v-star-perfect-astar-heuristic': {
        # The renderer sets inline colors on the Manhattan and perfect heuristic buttons and legend.
        'color-contrast': '#astar-heuristic-viz :is(button[style*="background: rgb(59, 130, 246)"], '
                          'button[style*="background: rgb(99, 102, 241)"], '
                          'strong:is([style="color:#3b82f6;"], [style="color:#6366f1;"]))',
    },
}


@pytest.fixture
def audit_page(page, client):
    """Serve browser requests through Flask's offline test client."""
    def serve(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) != ('http', 'site.test'):
            route.abort()
            return

        with client.get(url.path, query_string=url.query) as response:
            route.fulfill(status=response.status_code, content_type=response.content_type,
                          body=response.get_data())

    page.route('**/*', serve)
    return page


def sitemap_urls(client):
    response = client.get('/sitemap.xml')
    assert response.status_code == 200
    sitemap = ElementTree.fromstring(response.data)
    entries = sitemap.findall('{*}url/{*}loc')
    assert entries, 'The sitemap must list pages to audit'
    paths = set()
    for entry in entries:
        url = urlsplit(entry.text)
        paths.add(url.path + (f'?{url.query}' if url.query else ''))
    return sorted(paths)


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_sitemap_accessibility(audit_page, client, width):
    assert AXE_SCRIPT.is_file(), 'Run npm ci to install the pinned axe-core script'
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    findings = []

    for path in sitemap_urls(client):
        response = page.goto(ORIGIN + path, wait_until='load')
        assert response.status == 200, f'{path} returned {response.status}'
        assert 'text/html' in response.headers['content-type'], path
        page.add_script_tag(path=AXE_SCRIPT)
        violations = page.evaluate(
            """async (exceptions) => {
                const {violations} = await axe.run();
                return violations.map(violation => {
                    const selector = exceptions[violation.id];
                    const nodes = violation.nodes.filter(({target}) =>
                        !selector || target.length !== 1 || typeof target[0] !== 'string' ||
                        !document.querySelector(target[0])?.matches(selector)
                    );
                    return {id: violation.id, nodes};
                });
            }""",
            EXCEPTIONS.get(path, {}),
        )

        for violation in violations:
            for node in violation['nodes']:
                if node['impact'] in BLOCKING_IMPACTS:
                    findings.append(
                        f"{path} | {violation['id']} | {node['impact']} | {node['target']}"
                    )

    assert not findings, '\n' + '\n'.join(findings)


def test_mobile_menu_reports_expanded_state(audit_page):
    page = audit_page
    page.set_viewport_size({'width': 390, 'height': 800})
    page.goto(ORIGIN + '/')
    toggle = page.get_by_role('button', name='Main menu')
    menu = page.locator('#mobile-menu')

    expect(toggle).to_have_attribute('aria-expanded', 'false', timeout=1000)
    expect(toggle).to_have_attribute('aria-controls', 'mobile-menu')
    expect(menu).to_be_hidden()
    toggle.press('Enter')
    expect(toggle).to_have_attribute('aria-expanded', 'true')
    expect(menu).to_be_visible()
    toggle.press('Enter')
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(menu).to_be_hidden()
