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

EXCEPTIONS = {}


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


@pytest.mark.parametrize('width', [320, 360, 390, 430])
def test_bloom_bit_indices_do_not_overlap_values(audit_page, width):
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + '/blog/bloom-filters-probabilistic-membership')
    viz = page.locator('#bloom-filter-viz')
    viz.get_by_role('button', name='Seed example words').click()
    viz.get_by_role('button', name='Find a false positive').click()
    grid = viz.locator('div[style*="grid-template-columns"]')
    cells = grid.locator(':scope > div')
    expect(cells).to_have_count(32)

    overlapping_indices = cells.evaluate_all("""cells => cells.flatMap(cell => {
        const digit = document.createRange();
        digit.selectNode(cell.firstChild);
        const value = digit.getBoundingClientRect();
        const index = cell.querySelector('span');
        const label = index.getBoundingClientRect();
        const overlaps = value.left < label.right && label.left < value.right &&
                         value.top < label.bottom && label.top < value.bottom;
        return overlaps ? [index.textContent] : [];
    })""")

    assert overlapping_indices == []
    assert grid.evaluate('grid => grid.scrollWidth === grid.clientWidth')


def test_min_cut_result_text_contrast(audit_page):
    page = audit_page
    page.goto(ORIGIN + '/blog/min-cut-max-flow-theorem')
    viz = page.locator('#min-cut-viz')
    viz.get_by_role('button', name='Run Max Flow').click()
    viz.get_by_role('button', name='Find Min Cut').click()
    expect(viz.get_by_text('Min Cut Found', exact=False)).to_be_visible()
    page.add_script_tag(path=AXE_SCRIPT)

    findings = page.evaluate("""async () => {
        const {violations} = await axe.run('#min-cut-viz', {runOnly: ['color-contrast']});
        return violations.flatMap(violation => violation.nodes.map(node => node.failureSummary));
    }""")

    assert findings == []


def test_exam_builder_sliders_have_their_visible_names(audit_page):
    page = audit_page
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling')
    builder = page.locator('#exam-scheduling-builder')

    for name in ('Exams', 'Rooms', 'Proctors'):
        slider = builder.get_by_role('slider', name=name, exact=True)
        expect(slider).to_be_visible(timeout=1000)
        value = int(slider.input_value())
        slider.press('ArrowRight')
        expect(slider).to_have_value(str(value + 1))


@pytest.mark.parametrize('path', ['/blog/secretary-problem-hiring', '/blog/secretary-problem-interview'])
@pytest.mark.parametrize(('width', 'key', 'offset'), [
    (390, 'ArrowRight', 'scrollLeft'),
    (1280, 'ArrowDown', 'scrollTop'),
], ids=['mobile', 'desktop'])
def test_secretary_candidate_grid_scrolls_by_keyboard(audit_page, path, width, key, offset):
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + path)
    viz = page.locator('#secretary-problem-viz')
    grid = viz.get_by_role('region', name='Latest Simulation')
    viz.get_by_role('button', name='Reset').focus()

    page.keyboard.press('Tab')
    expect(grid).to_be_focused(timeout=1000)
    assert grid.evaluate('(grid, offset) => grid[offset]', offset) == 0
    page.keyboard.press(key)
    page.wait_for_function('([grid, offset]) => grid[offset] > 0',
                           arg=[grid.element_handle(), offset], timeout=1000)
