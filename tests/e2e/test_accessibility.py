"""Run axe on the initial rendered state of every sitemap page."""

from pathlib import Path
import re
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


RGB_RE = re.compile(r'rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)')
MIN_SVG_CONTRAST = 4.5

# axe-core's color-contrast rule skips SVG <text> elements, so read the
# browser-computed fill of each diagram label and its backing <rect>/<circle>.
COLLECT_SVG_LABELS_JS = """(selector) => {
    const svg = document.querySelector(`${selector} svg`);
    if (!svg) return null;
    const effOpacity = (el) => {
        let op = 1;
        for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
            op *= parseFloat(getComputedStyle(cur).opacity || '1');
        }
        return op;
    };
    return Array.from(svg.querySelectorAll('text')).map((el) => {
        const bg = el.previousElementSibling;
        const tStyle = getComputedStyle(el);
        const bgStyle = bg ? getComputedStyle(bg) : null;
        const tBox = el.getBoundingClientRect();
        const bgBox = bg ? bg.getBoundingClientRect() : null;
        return {
            text: el.textContent.trim(),
            bgTag: bg ? bg.tagName.toLowerCase() : null,
            fg: tStyle.fill,
            bg: bgStyle ? bgStyle.fill : null,
            fgFillOpacity: parseFloat(tStyle.fillOpacity || '1'),
            bgFillOpacity: bgStyle ? parseFloat(bgStyle.fillOpacity || '1') : 0,
            opacity: Math.min(effOpacity(el), bg ? effOpacity(bg) : 0),
            visible: Boolean(
                bgStyle && bgBox &&
                tStyle.visibility === 'visible' && bgStyle.visibility === 'visible' &&
                tStyle.display !== 'none' && bgStyle.display !== 'none' &&
                tBox.width > 0 && tBox.height > 0 &&
                bgBox.width > 0 && bgBox.height > 0
            ),
            insideBgBox: Boolean(
                bgBox &&
                tBox.left >= bgBox.left - 1 && tBox.right <= bgBox.right + 1 &&
                tBox.top >= bgBox.top - 1 && tBox.bottom <= bgBox.bottom + 1
            ),
        };
    });
}"""


def _contrast_ratio(fg_str, bg_str):
    def parse_lum(color):
        match = RGB_RE.fullmatch(color or '')
        assert match, f'Unexpected RGB value: {color!r}'
        r, g, b = int(match.group(1)), int(match.group(2)), int(match.group(3))
        alpha = float(match.group(4)) if match.group(4) is not None else 1.0
        assert alpha == 1.0, f'Expected opaque SVG fill, got {color!r}'
        linear = [
            (c / 255.0) / 12.92 if (c / 255.0) <= 0.04045 else (((c / 255.0) + 0.055) / 1.055) ** 2.4
            for c in (r, g, b)
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2], f'#{r:02x}{g:02x}{b:02x}'

    l1, fg_hex = parse_lum(fg_str)
    l2, bg_hex = parse_lum(bg_str)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05), fg_hex, bg_hex


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_exam_diagram_svg_text_contrast(audit_page, width):
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')

    step = page.locator('#exam-scheduling-viz')
    builder = page.locator('#exam-scheduling-builder')
    findings = []
    seen_pairs = set()

    def check(selector, state_name, required_nodes, required_edges):
        labels = page.evaluate(COLLECT_SVG_LABELS_JS, selector)
        assert labels, f'{state_name}: missing SVG text under {selector}'
        node_fills = {}
        edge_fills = {}
        for item in labels:
            assert item['bgTag'] in {'rect', 'circle'}, f'{state_name}: unexpected backing element {item}'
            assert item['visible'], f'{state_name}: SVG text or backing shape not visible {item}'
            assert item['insideBgBox'], f'{state_name}: SVG text overflows backing box {item}'
            assert item['opacity'] == 1.0, f'{state_name}: non-opaque ancestor opacity {item}'
            assert item['fgFillOpacity'] == 1.0 and item['bgFillOpacity'] == 1.0, (
                f'{state_name}: non-opaque SVG fill-opacity {item}'
            )
            ratio, fg_hex, bg_hex = _contrast_ratio(item['fg'], item['bg'])
            seen_pairs.add((item['bgTag'], fg_hex, bg_hex))
            if item['bgTag'] == 'circle':
                node_fills[item['text']] = (fg_hex, bg_hex)
            else:
                edge_fills.setdefault(item['text'], set()).add((fg_hex, bg_hex))
            if ratio < MIN_SVG_CONTRAST:
                findings.append(
                    f"{state_name} | {item['bgTag']} | {item['text']} | "
                    f"{fg_hex} on {bg_hex} | {ratio:.2f}:1 < {MIN_SVG_CONTRAST}:1"
                )
        assert set(required_nodes) <= set(node_fills), f'{state_name}: missing node labels'
        assert set(required_edges) <= set(edge_fills), f'{state_name}: missing edge labels'
        return node_fills, edge_fills

    expect(step.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    init_nodes, init_edges = check('#exam-scheduling-viz', 'step_initial', {'S', 'T', 'E1r', 'R1', 'P1'}, {'0/5'})

    step_button = step.get_by_role('button', name='▶ Step', exact=True)
    step_button.click()
    expect(step.get_by_text('Path: S → E1r → R1 → T')).to_be_visible()
    hi_nodes, hi_edges = check(
        '#exam-scheduling-viz', 'step_highlighted', {'S', 'T', 'E1r', 'E2r', 'R1', 'R2', 'P1'}, {'0/1', '0/5'}
    )
    for node_id in ('S', 'E1r', 'R1', 'T'):
        assert hi_nodes[node_id] != init_nodes[node_id], f'Expected {node_id} to switch to highlight colors'
    assert hi_edges['0/1'] != hi_edges['0/5'], 'Expected highlighted edge label colors to differ from 0/5'
    highlighted_edge_pair = next(iter(hi_edges['0/1']))
    zero_flow_edge_pair = next(iter(init_edges['0/5']))

    # Step through the remaining room paths to reach the first two proctor paths,
    # covering highlighted 0/5 and highlighted 1/5 edge labels alongside active 1/1 labels.
    for _ in range(8):
        step_button.click()
    expect(step.get_by_text('Path: S → E1p → P1 → T')).to_be_visible()
    _, proctor_zero_edges = check(
        '#exam-scheduling-viz', 'step_highlighted_proctor_zero',
        {'S', 'T', 'E1p', 'E2p', 'P1', 'P2'}, {'0/1', '1/1', '0/5'},
    )
    assert proctor_zero_edges['0/5'] == {highlighted_edge_pair, zero_flow_edge_pair}

    step_button.click()
    step_button.click()
    expect(step.get_by_text('Path: S → E2p → P1 → T')).to_be_visible()
    _, proctor_active_edges = check(
        '#exam-scheduling-viz', 'step_highlighted_proctor_active',
        {'S', 'T', 'E2p', 'P1', 'P2'}, {'0/1', '1/1', '1/5', '0/5'},
    )
    assert proctor_active_edges['1/5'] == {highlighted_edge_pair}

    step.get_by_role('button', name='⚡ Run All', exact=True).click()
    expect(step.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
    done_nodes, done_edges = check(
        '#exam-scheduling-viz', 'step_done', {'S', 'T', 'E1r', 'R1', 'P1'}, {'1/1', '4/5', '0/5'}
    )
    assert done_edges['1/1'] != done_edges['0/5'], 'Expected active-flow edge label colors to differ from 0/5'
    assert len({done_nodes[n] for n in ('S', 'T', 'E1r', 'R1', 'P1')}) == 5

    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('✅ Feasible!', exact=True)).to_be_visible()
    expect(builder.get_by_text('Max flow = 8 = 2 × 4', exact=False)).to_be_visible()
    check('#exam-scheduling-builder', 'builder_feasible', {'S', 'T', 'E1r', 'R1', 'R4', 'P1'}, {'1/1', '4/5', '0/5'})

    builder.get_by_role('slider', name='Rooms', exact=True).fill('3')
    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('❌ Infeasible', exact=True)).to_be_visible()
    expect(builder.get_by_text('Flow = 7 / 8', exact=False)).to_be_visible()
    infeas_nodes, _ = check(
        '#exam-scheduling-builder', 'builder_infeasible', {'S', 'T', 'E1r', 'R1', 'R3', 'P1'}, {'1/1', '4/5', '0/5'}
    )
    assert 'R4' not in infeas_nodes, 'Expected R4 to be absent when Rooms=3'
    assert len(seen_pairs) == 9, f'Expected all 9 audited SVG label color pairs, got {sorted(seen_pairs)}'

    assert findings == [], '\n' + '\n'.join(findings)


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
