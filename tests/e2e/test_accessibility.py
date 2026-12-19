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


CHECK_EXAM_SVG_LAYERS_JS = """(selector) => {
    const svg = document.querySelector(`${selector} svg`);
    if (!svg) return null;
    const ordered = Array.from(svg.querySelectorAll('line, rect, text, circle'));
    const idx = new Map(ordered.map((el, i) => [el, i]));
    const lines = ordered.filter(el => el.tagName.toLowerCase() === 'line');
    const rects = ordered.filter(el => el.tagName.toLowerCase() === 'rect');
    const circles = ordered.filter(el => el.tagName.toLowerCase() === 'circle');
    if (!lines.length || !rects.length || !circles.length) return { empty: true };

    const badLabelPairs = rects.filter(r => {
        const next = r.nextElementSibling;
        return !next || next.tagName.toLowerCase() !== 'text';
    }).length;
    const maxLineIdx = Math.max(...lines.map(el => idx.get(el)));
    const minRectIdx = Math.min(...rects.map(el => idx.get(el)));
    const maxLabelTextIdx = badLabelPairs
        ? Infinity
        : Math.max(...rects.map(r => idx.get(r.nextElementSibling)));
    const minCircleIdx = Math.min(...circles.map(el => idx.get(el)));

    const pillEntries = rects.map(rect => ({
        rect,
        text: rect.nextElementSibling,
        x: parseFloat(rect.getAttribute('x')),
        y: parseFloat(rect.getAttribute('y')),
        w: parseFloat(rect.getAttribute('width')),
        h: parseFloat(rect.getAttribute('height')),
        rx: parseFloat(rect.getAttribute('rx') || '0'),
    }));
    let labelOverlaps = 0;
    for (let i = 0; i < pillEntries.length; i++) {
        for (let j = i + 1; j < pillEntries.length; j++) {
            const a = pillEntries[i], b = pillEntries[j];
            if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) {
                labelOverlaps++;
            }
        }
    }

    // Secondary rendered hit-test using exact element identity; DOM order above is
    // the complete guard for short, stroke-only, marker-only, or off-viewport cases.
    svg.scrollIntoView({ block: 'center', inline: 'center' });
    const ctm = svg.getScreenCTM();
    const inRounded = (px, py, b) => {
        if (px < b.x || px > b.x + b.w || py < b.y || py > b.y + b.h) return false;
        const cx = Math.min(Math.max(px, b.x + b.rx), b.x + b.w - b.rx);
        const cy = Math.min(Math.max(py, b.y + b.rx), b.y + b.h - b.rx);
        return (px - cx) ** 2 + (py - cy) ** 2 <= b.rx * b.rx;
    };
    let testedCrossings = 0;
    let lineOverLabelHits = 0;
    let outOfViewportPoints = 0;
    for (const ln of lines) {
        const x1 = parseFloat(ln.getAttribute('x1')), y1 = parseFloat(ln.getAttribute('y1'));
        const x2 = parseFloat(ln.getAttribute('x2')), y2 = parseFloat(ln.getAttribute('y2'));
        for (const p of pillEntries) {
            const pts = [];
            for (let k = 0; k <= 200; k++) {
                const t = k / 200;
                const px = x1 + t * (x2 - x1), py = y1 + t * (y2 - y1);
                if (inRounded(px, py, p)) pts.push([px, py]);
            }
            if (!pts.length) continue;
            const [mx, my] = pts[Math.floor(pts.length / 2)];
            const pt = svg.createSVGPoint();
            pt.x = mx; pt.y = my;
            const sp = pt.matrixTransform(ctm);
            if (sp.x < 0 || sp.x > window.innerWidth || sp.y < 0 || sp.y > window.innerHeight) {
                outOfViewportPoints++;
                continue;
            }
            const stack = document.elementsFromPoint(sp.x, sp.y);
            const linePos = stack.indexOf(ln);
            const rectPos = stack.indexOf(p.rect);
            const textPos = p.text ? stack.indexOf(p.text) : -1;
            const labelPos = [rectPos, textPos].filter(i => i !== -1);
            if (linePos !== -1 && labelPos.length > 0) {
                testedCrossings++;
                if (linePos < Math.min(...labelPos)) {
                    lineOverLabelHits++;
                }
            }
        }
    }
    return {
        labelCount: rects.length,
        allLinesBeforeAllLabels: maxLineIdx < minRectIdx,
        allLabelsBeforeAllNodes: maxLabelTextIdx < minCircleIdx,
        badLabelPairs,
        labelOverlaps,
        outOfViewportPoints,
        testedCrossings,
        lineOverLabelHits,
    };
}"""


def test_exam_diagram_edges_paint_behind_labels(audit_page):
    page = audit_page
    page.set_viewport_size({'width': 1280, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')
    step = page.locator('#exam-scheduling-viz')
    builder = page.locator('#exam-scheduling-builder')

    def assert_clean(selector, state_name, expected_labels, min_crossings):
        res = page.evaluate(CHECK_EXAM_SVG_LAYERS_JS, selector)
        assert res['labelCount'] == expected_labels, f'{state_name}: {res}'
        assert res['allLinesBeforeAllLabels'] is True, f'{state_name}: {res}'
        assert res['allLabelsBeforeAllNodes'] is True, f'{state_name}: {res}'
        assert res['badLabelPairs'] == 0, f'{state_name}: {res}'
        assert res['labelOverlaps'] == 0, f'{state_name}: {res}'
        assert res['outOfViewportPoints'] == 0, f'{state_name}: {res}'
        assert res['testedCrossings'] >= min_crossings, f'{state_name}: {res}'
        assert res['lineOverLabelHits'] == 0, f'{state_name}: {res}'

    expect(step.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    assert_clean('#exam-scheduling-viz', 'step_initial', expected_labels=2, min_crossings=0)

    step.get_by_role('button', name='▶ Step', exact=True).click()
    expect(step.get_by_text('Path: S → E1r → R1 → T')).to_be_visible()
    assert_clean('#exam-scheduling-viz', 'step_path1', expected_labels=5, min_crossings=1)

    step.get_by_role('button', name='⚡ Run All', exact=True).click()
    expect(step.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
    assert_clean('#exam-scheduling-viz', 'step_completed', expected_labels=22, min_crossings=5)

    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('✅ Feasible!', exact=True)).to_be_visible()
    expect(builder.get_by_text('Max flow = 8 = 2 × 4', exact=False)).to_be_visible()
    assert_clean('#exam-scheduling-builder', 'builder_default_solved', expected_labels=22, min_crossings=5)

    builder.get_by_role('slider', name='Rooms', exact=True).fill('3')
    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('❌ Infeasible', exact=True)).to_be_visible()
    assert_clean('#exam-scheduling-builder', 'builder_infeasible', expected_labels=19, min_crossings=3)


@pytest.mark.parametrize('width', [320, 390, 1280], ids=['narrow', 'mobile', 'desktop'])
def test_exam_diagram_labels_stay_readable_across_viewports(audit_page, width):
    assert AXE_SCRIPT.is_file(), 'Run npm ci to install the pinned axe-core script'
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')

    step = page.locator('#exam-scheduling-viz')
    builder = page.locator('#exam-scheduling-builder')

    # Builder starts without an SVG and must not overflow horizontally.
    assert page.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth')
    expect(builder.locator('svg')).to_have_count(0)

    def check_diagram(selector, region_name, expect_scroll_zero=True):
        metrics = page.evaluate("""(sel) => {
            const svg = document.querySelector(`${sel} svg`);
            const wrap = svg.parentElement;
            const svgRect = svg.getBoundingClientRect();
            const clippedElements = Array.from(
                svg.querySelectorAll('circle, rect, line, text')
            ).filter((el) => {
                const r = el.getBoundingClientRect();
                return r.left < svgRect.left || r.right > svgRect.right ||
                       r.top < svgRect.top || r.bottom > svgRect.bottom;
            });
            const items = Array.from(svg.querySelectorAll('text')).map((el) => {
                const bg = el.previousElementSibling;
                const t = el.getBoundingClientRect();
                const b = bg.getBoundingClientRect();
                // Use each text element's CTM so vertical or transform scaling cannot hide undersized text.
                const ctm = el.getScreenCTM();
                const textScale = ctm
                    ? Math.min(Math.hypot(ctm.a, ctm.b), Math.hypot(ctm.c, ctm.d))
                    : 0;
                return {
                    text: el.textContent.trim(),
                    kind: bg.tagName.toLowerCase() === 'circle' ? 'node' : 'edge',
                    effPx: parseFloat(getComputedStyle(el).fontSize) * textScale,
                    overhangBg: t.left < b.left || t.right > b.right ||
                                t.top < b.top || t.bottom > b.bottom,
                    t, b,
                };
            });
            const overlaps = (a, b) =>
                Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.1 &&
                Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.1;
            let pairOverlaps = 0;
            for (let i = 0; i < items.length; i++) {
                for (let j = i + 1; j < items.length; j++) {
                    if (overlaps(items[i].t, items[j].t) || overlaps(items[i].b, items[j].b)) {
                        pairOverlaps++;
                    }
                }
            }
            const ordered = Array.from(svg.querySelectorAll('line, rect, text, circle'));
            const idx = new Map(ordered.map((el, i) => [el, i]));
            const lines = ordered.filter(el => el.tagName.toLowerCase() === 'line');
            const rects = ordered.filter(el => el.tagName.toLowerCase() === 'rect');
            const circles = ordered.filter(el => el.tagName.toLowerCase() === 'circle');
            const badLabelPairs = rects.filter(r => {
                const next = r.nextElementSibling;
                return !next || next.tagName.toLowerCase() !== 'text';
            }).length;
            const maxLineIdx = Math.max(...lines.map(el => idx.get(el)));
            const minRectIdx = Math.min(...rects.map(el => idx.get(el)));
            const maxLabelTextIdx = badLabelPairs
                ? Infinity
                : Math.max(...rects.map(r => idx.get(r.nextElementSibling)));
            const minCircleIdx = Math.min(...circles.map(el => idx.get(el)));
            const edges = items.filter(x => x.kind === 'edge');
            const nodes = items.filter(x => x.kind === 'node');
            const longNodes = nodes.filter(x => x.text.length > 2);
            const shortNodes = nodes.filter(x => x.text.length <= 2);
            return {
                docOverflow: document.documentElement.scrollWidth - window.innerWidth,
                svgWidth: svgRect.width,
                wrapClientWidth: wrap.clientWidth,
                wrapScrollWidth: wrap.scrollWidth,
                tabIndex: wrap.getAttribute('tabindex'),
                edgeCount: edges.length,
                longNodeCount: longNodes.length,
                shortNodeCount: shortNodes.length,
                minEdgePx: Math.min(...edges.map(x => x.effPx)),
                minLongNodePx: Math.min(...longNodes.map(x => x.effPx)),
                minShortNodePx: Math.min(...shortNodes.map(x => x.effPx)),
                clippedCount: clippedElements.length,
                overhangBgCount: items.filter(x => x.overhangBg).length,
                pairOverlaps,
                allLinesBeforeAllLabels: maxLineIdx < minRectIdx,
                allLabelsBeforeAllNodes: maxLabelTextIdx < minCircleIdx,
            };
        }""", selector)

        assert metrics['docOverflow'] == 0, metrics
        assert metrics['svgWidth'] >= 700, metrics
        assert metrics['edgeCount'] > 0 and metrics['longNodeCount'] > 0 and metrics['shortNodeCount'] > 0, metrics
        assert metrics['minEdgePx'] >= 9.0, metrics
        assert metrics['minLongNodePx'] >= 10.0, metrics
        assert metrics['minShortNodePx'] >= 12.0, metrics
        assert metrics['clippedCount'] == 0, metrics
        assert metrics['overhangBgCount'] == 0, metrics
        assert metrics['pairOverlaps'] == 0, metrics
        assert metrics['allLinesBeforeAllLabels'] is True, metrics
        assert metrics['allLabelsBeforeAllNodes'] is True, metrics

        region = page.locator(selector).get_by_role('region', name=region_name)
        if width < 838:
            assert metrics['wrapScrollWidth'] > metrics['wrapClientWidth'], metrics
            assert metrics['tabIndex'] == '0', metrics
            region.focus()
            expect(region).to_be_focused(timeout=1000)
            before_scroll = region.evaluate('el => el.scrollLeft')
            if expect_scroll_zero:
                assert before_scroll == 0
            page.keyboard.press('ArrowRight')
            page.wait_for_function(
                '([el, prev]) => el.scrollLeft > prev',
                arg=[region.element_handle(), before_scroll],
                timeout=1000,
            )
        else:
            assert metrics['wrapScrollWidth'] == metrics['wrapClientWidth'], metrics
            assert metrics['tabIndex'] is None, metrics

    # Stepper initial and completed states (preserving horizontal pan across Run All)
    check_diagram('#exam-scheduling-viz', 'Step-through exam scheduling flow network', expect_scroll_zero=True)
    step.get_by_role('button', name='⚡ Run All', exact=True).click()
    expect(step.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
    if width < 838:
        step_region = step.get_by_role('region', name='Step-through exam scheduling flow network')
        assert step_region.evaluate('el => el.scrollLeft') > 0
    check_diagram('#exam-scheduling-viz', 'Step-through exam scheduling flow network', expect_scroll_zero=False)

    # Builder completed default (4/4/2 feasible): keyboard activation keeps focus on Build & Solve
    # so the next Tab enters the scrollable diagram on narrow screens and skips it on desktop.
    solve_btn = builder.get_by_role('button', name='Build & Solve')
    solve_btn.focus()
    page.keyboard.press('Enter')
    expect(builder.get_by_text('✅ Feasible!', exact=True)).to_be_visible()
    expect(solve_btn).to_be_focused(timeout=1000)
    page.keyboard.press('Tab')
    builder_region = builder.get_by_role('region', name='Custom exam scheduling flow network')
    if width < 838:
        expect(builder_region).to_be_focused(timeout=1000)
    else:
        expect(builder_region).not_to_be_focused()
    check_diagram('#exam-scheduling-builder', 'Custom exam scheduling flow network', expect_scroll_zero=True)

    builder.get_by_role('slider', name='Rooms', exact=True).fill('3')
    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('❌ Infeasible', exact=True)).to_be_visible()
    check_diagram('#exam-scheduling-builder', 'Custom exam scheduling flow network', expect_scroll_zero=True)

    builder.get_by_role('slider', name='Exams', exact=True).fill('8')
    builder.get_by_role('slider', name='Rooms', exact=True).fill('8')
    builder.get_by_role('slider', name='Proctors', exact=True).fill('4')
    builder.get_by_role('button', name='Build & Solve').click()
    expect(builder.get_by_text('✅ Feasible!', exact=True)).to_be_visible()
    check_diagram('#exam-scheduling-builder', 'Custom exam scheduling flow network', expect_scroll_zero=True)

    # Solved interactive diagrams must have zero blocking axe violations at every viewport.
    page.add_script_tag(path=AXE_SCRIPT)
    axe_findings = page.evaluate("""async () => {
        const blocking = new Set(['serious', 'critical']);
        const out = [];
        for (const sel of ['#exam-scheduling-viz', '#exam-scheduling-builder']) {
            const {violations} = await axe.run(sel);
            for (const v of violations) {
                for (const n of v.nodes) {
                    if (blocking.has(n.impact)) {
                        out.push(`${sel} | ${v.id} | ${n.impact} | ${n.target}`);
                    }
                }
            }
        }
        return out;
    }""")
    assert axe_findings == [], axe_findings

    # ResizeObserver toggles tabindex cleanly across the overflow boundary without re-rendering.
    if width == 390:
        step_region = step.get_by_role('region', name='Step-through exam scheduling flow network')
        builder_region = builder.get_by_role('region', name='Custom exam scheduling flow network')
        page.set_viewport_size({'width': 1280, 'height': 800})
        expect(step_region).not_to_have_attribute('tabindex', re.compile(r'.*'))
        expect(builder_region).not_to_have_attribute('tabindex', re.compile(r'.*'))
        page.set_viewport_size({'width': 390, 'height': 800})
        expect(step_region).to_have_attribute('tabindex', '0')
        expect(builder_region).to_have_attribute('tabindex', '0')


def _pan_exam_stepper_region(page, viz):
    region = viz.get_by_role('region', name='Step-through exam scheduling flow network')
    region.focus()
    expect(region).to_be_focused(timeout=1000)
    panned = region.evaluate('el => { el.scrollLeft = 120; return el.scrollLeft; }')
    assert panned == 120
    return region, panned


@pytest.mark.parametrize('width', [390, 1280], ids=['narrow', 'desktop'])
def test_exam_stepper_keeps_keyboard_focus_through_steps_completion_and_reset(audit_page, width):
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')

    viz = page.locator('#exam-scheduling-viz')
    step = viz.get_by_role('button', name='▶ Step', exact=True)
    run_all = viz.get_by_role('button', name='⚡ Run All', exact=True)
    reset = viz.get_by_role('button', name='↺ Reset', exact=True)
    region = viz.get_by_role('region', name='Step-through exam scheduling flow network')

    # Initial render must not steal keyboard focus from the document.
    assert page.evaluate('() => document.activeElement === document.body')

    panned_scroll = 0
    if width < 838:
        region, panned_scroll = _pan_exam_stepper_region(page, viz)
        page.keyboard.press('Tab')
        expect(step).to_be_focused(timeout=1000)
    else:
        step.focus()
        expect(step).to_be_focused(timeout=1000)

    # Alternate Enter and Space across all 8 find+push pairs (16 activations).
    for idx in range(16):
        key = 'Enter' if idx % 2 == 0 else 'Space'
        page.keyboard.press(key)
        if idx < 15:
            expect(step).to_be_enabled()
            expect(step).to_be_focused(timeout=1000)
            if width < 838:
                assert region.evaluate('el => el.scrollLeft') == panned_scroll
        else:
            expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
            expect(viz.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
            expect(step).to_be_disabled()
            expect(run_all).to_be_disabled()
            expect(reset).to_be_focused(timeout=1000)
            if width < 838:
                assert region.evaluate('el => el.scrollLeft') == panned_scroll

    # Reset is already focused on completion; activating it with Space keeps focus on Reset.
    page.keyboard.press('Space')
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(step).to_be_enabled()
    expect(run_all).to_be_enabled()
    expect(reset).to_be_focused(timeout=1000)
    if width < 838:
        assert region.evaluate('el => el.scrollLeft') == 0


@pytest.mark.parametrize('width', [390, 1280], ids=['narrow', 'desktop'])
@pytest.mark.parametrize('key', ['Enter', 'Space'])
def test_exam_stepper_run_all_and_reset_preserve_focus_and_scroll(audit_page, width, key):
    page = audit_page
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')

    viz = page.locator('#exam-scheduling-viz')
    step = viz.get_by_role('button', name='▶ Step', exact=True)
    run_all = viz.get_by_role('button', name='⚡ Run All', exact=True)
    reset = viz.get_by_role('button', name='↺ Reset', exact=True)
    region = viz.get_by_role('region', name='Step-through exam scheduling flow network')

    assert page.evaluate('() => document.activeElement === document.body')

    panned_scroll = 0
    if width < 838:
        region, panned_scroll = _pan_exam_stepper_region(page, viz)

    run_all.focus()
    expect(run_all).to_be_focused(timeout=1000)
    page.keyboard.press(key)

    expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
    expect(step).to_be_disabled()
    expect(run_all).to_be_disabled()
    expect(reset).to_be_focused(timeout=1000)
    if width < 838:
        assert region.evaluate('el => el.scrollLeft') == panned_scroll

    page.keyboard.press(key)
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(step).to_be_enabled()
    expect(run_all).to_be_enabled()
    expect(reset).to_be_focused(timeout=1000)
    if width < 838:
        assert region.evaluate('el => el.scrollLeft') == 0


def test_exam_stepper_pointer_clicks_and_external_focus(audit_page):
    page = audit_page
    page.set_viewport_size({'width': 390, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')

    viz = page.locator('#exam-scheduling-viz')
    step = viz.get_by_role('button', name='▶ Step', exact=True)
    run_all = viz.get_by_role('button', name='⚡ Run All', exact=True)
    reset = viz.get_by_role('button', name='↺ Reset', exact=True)
    external = page.locator('#exam-scheduling-builder').get_by_role('slider', name='Exams', exact=True)

    # Programmatic activation while focus is elsewhere must not steal focus into the stepper.
    external.focus()
    expect(external).to_be_focused(timeout=1000)
    step.evaluate('el => el.click()')
    expect(viz.get_by_text('Path: S → E1r → R1 → T')).to_be_visible()
    expect(external).to_be_focused(timeout=1000)

    # Pointer click preserves diagram scroll, avoids keyboard focus ring, and keeps the control active.
    region, panned_scroll = _pan_exam_stepper_region(page, viz)
    step.click()
    expect(viz.get_by_text('Flow: 1 / Target: 8')).to_be_visible()
    assert region.evaluate('el => el.scrollLeft') == panned_scroll
    expect(step).to_be_focused(timeout=1000)
    assert page.evaluate('() => document.activeElement.matches(":focus-visible")') is False

    # Continuing with Enter after a pointer click advances instead of dropping to document.body.
    page.keyboard.press('Enter')
    expect(viz.get_by_text('Path: S → E2r → R2 → T')).to_be_visible()
    expect(step).to_be_focused(timeout=1000)

    # Pointer Run All moves focus to Reset without showing a keyboard focus ring, preserving scroll.
    run_all.click()
    expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
    assert region.evaluate('el => el.scrollLeft') == panned_scroll
    expect(reset).to_be_focused(timeout=1000)
    assert page.evaluate('() => document.activeElement.matches(":focus-visible")') is False

    reset.click()
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    assert region.evaluate('el => el.scrollLeft') == 0
    expect(reset).to_be_focused(timeout=1000)
    assert page.evaluate('() => document.activeElement.matches(":focus-visible")') is False


def _hold_key(page, key, repeats=4, before_release=None):
    # A second keyboard.down() of a key that is still down is sent with
    # event.repeat set, the way a held physical key auto-repeats.
    page.keyboard.down(key)
    for _ in range(repeats):
        page.keyboard.down(key)
    if before_release:
        before_release()
    page.keyboard.up(key)


COUNT_RESET_CLICKS_JS = """() => {
    window.__resetClicks = 0;
    document.querySelector('#exam-scheduling-viz').addEventListener('click', (e) => {
        if (e.target.textContent === '↺ Reset') window.__resetClicks++;
    }, true);
}"""


def _open_exam_stepper(page):
    page.set_viewport_size({'width': 1280, 'height': 800})
    page.goto(ORIGIN + '/blog/max-flow-exam-scheduling', wait_until='load')
    viz = page.locator('#exam-scheduling-viz')
    return (
        viz,
        viz.get_by_role('button', name='▶ Step', exact=True),
        viz.get_by_role('button', name='⚡ Run All', exact=True),
        viz.get_by_role('button', name='↺ Reset', exact=True),
    )


def _expect_completed_with_reset_focused(viz, step, run_all, reset):
    expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
    expect(viz.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
    expect(step).to_be_disabled()
    expect(run_all).to_be_disabled()
    expect(reset).to_be_focused(timeout=1000)


@pytest.mark.parametrize('control', ['step', 'run_all'])
def test_exam_stepper_held_enter_on_completion_does_not_reset(audit_page, control):
    page = audit_page
    viz, step, run_all, reset = _open_exam_stepper(page)
    page.evaluate(COUNT_RESET_CLICKS_JS)

    if control == 'step':
        step.focus()
        # 15 single presses leave one push before completion.
        for _ in range(15):
            page.keyboard.press('Enter')
        expect(viz.get_by_text('Flow: 7 / Target: 8')).to_be_visible()
        expect(step).to_be_focused(timeout=1000)
    else:
        run_all.focus()

    # The first keydown completes the run and hands focus to Reset; the
    # auto-repeated keydowns that follow must not activate Reset.
    _hold_key(page, 'Enter')
    _expect_completed_with_reset_focused(viz, step, run_all, reset)
    assert page.evaluate('window.__resetClicks') == 0

    # A fresh press after release resets exactly once and keeps focus on Reset.
    page.keyboard.press('Enter')
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    assert page.evaluate('window.__resetClicks') == 1
    expect(viz.get_by_text('Click Step to find the first BFS augmenting path.', exact=True)).to_be_visible()
    expect(step).to_be_enabled()
    expect(reset).to_be_focused(timeout=1000)

    # Tab order is unchanged: Shift+Tab reaches Run All, and holding Enter
    # there completes a second run without resetting it.
    page.keyboard.press('Shift+Tab')
    expect(run_all).to_be_focused(timeout=1000)
    _hold_key(page, 'Enter')
    _expect_completed_with_reset_focused(viz, step, run_all, reset)
    assert page.evaluate('window.__resetClicks') == 1


def test_exam_stepper_held_enter_on_step_advances_once(audit_page):
    page = audit_page
    viz, step, _, _ = _open_exam_stepper(page)

    step.focus()
    _hold_key(page, 'Enter')
    expect(viz.get_by_text('Path: S → E1r → R1 → T')).to_be_visible()
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(step).to_be_focused(timeout=1000)

    # The next separate press still pushes the pending path.
    page.keyboard.press('Enter')
    expect(viz.get_by_text('Flow: 1 / Target: 8')).to_be_visible()
    expect(step).to_be_focused(timeout=1000)


def test_exam_stepper_held_space_and_pointer_still_activate_once(audit_page):
    page = audit_page
    viz, step, run_all, reset = _open_exam_stepper(page)
    page.evaluate(COUNT_RESET_CLICKS_JS)

    def expect_not_yet_run():
        expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
        expect(run_all).to_be_focused(timeout=1000)

    # Space activates on keyup, so a held Space does nothing until release,
    # then completes Run All once.
    run_all.focus()
    _hold_key(page, 'Space', before_release=expect_not_yet_run)
    _expect_completed_with_reset_focused(viz, step, run_all, reset)
    assert page.evaluate('window.__resetClicks') == 0

    _hold_key(page, 'Space')
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(reset).to_be_focused(timeout=1000)
    assert page.evaluate('window.__resetClicks') == 1

    # Pointer clicks carry no repeat flag and keep working after keyboard use.
    step.click()
    expect(viz.get_by_text('Path: S → E1r → R1 → T')).to_be_visible()
    run_all.click()
    _expect_completed_with_reset_focused(viz, step, run_all, reset)
    reset.click()
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()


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
