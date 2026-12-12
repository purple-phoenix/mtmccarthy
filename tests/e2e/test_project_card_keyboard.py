"""Keyboard stops, focus visibility, and pointer behavior on project cards."""
import sys
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

import app as site

pytestmark = pytest.mark.e2e

ORIGIN = 'http://site.test'


@pytest.fixture
def project_cards_page(page, client):
    """Serve only the site's own resources through Flask's test client."""
    def serve(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) != ('http', 'site.test'):
            route.abort()
            return
        response = client.get(url.path, query_string=url.query)
        route.fulfill(status=response.status_code, content_type=response.content_type,
                      body=response.data)

    page.context.route('**/*', serve)
    return page


@pytest.fixture
def no_js_project_cards_page(browser, client):
    """Serve only the site's own resources with JavaScript disabled."""
    context = browser.new_context(java_script_enabled=False)

    def serve(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) != ('http', 'site.test'):
            route.abort()
            return
        response = client.get(url.path, query_string=url.query)
        route.fulfill(status=response.status_code, content_type=response.content_type,
                      body=response.data)

    context.route('**/*', serve)
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


def _active_link_info(page, cdp):
    """Read DOM metadata, computed accessible name, and focus geometry for activeElement."""
    info = page.evaluate("""() => {
        const el = document.activeElement;
        if (!el) return null;
        const rect = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        const outlineWidth = parseFloat(style.outlineWidth) || 0;
        const outlineOffset = parseFloat(style.outlineOffset) || 0;
        const hasRing = style.boxShadow && style.boxShadow !== 'none';
        const pad = Math.max(outlineWidth + outlineOffset, hasRing ? 4 : 0);
        const focusRect = {
            left: rect.left - pad,
            right: rect.right + pad,
            top: rect.top - pad,
            bottom: rect.bottom + pad,
        };
        const clippedEdges = [];
        let parent = el.parentElement;
        while (parent && parent !== document.documentElement) {
            const pStyle = getComputedStyle(parent);
            if (pStyle.overflowX === 'hidden' || pStyle.overflowX === 'clip') {
                const pRect = parent.getBoundingClientRect();
                if (focusRect.left < pRect.left - 0.5) clippedEdges.push('left');
                if (focusRect.right > pRect.right + 0.5) clippedEdges.push('right');
            }
            if (pStyle.overflowY === 'hidden' || pStyle.overflowY === 'clip') {
                const pRect = parent.getBoundingClientRect();
                if (focusRect.top < pRect.top - 0.5) clippedEdges.push('top');
                if (focusRect.bottom > pRect.bottom + 0.5) clippedEdges.push('bottom');
            }
            parent = parent.parentElement;
        }
        const nav = document.querySelector('nav');
        const navBottom = nav ? nav.getBoundingClientRect().bottom : 0;
        const viewportClipped = [];
        if (focusRect.top < navBottom - 0.5) viewportClipped.push('behind-header');
        if (focusRect.bottom > window.innerHeight + 0.5) viewportClipped.push('below-viewport');
        if (focusRect.left < -0.5) viewportClipped.push('left-viewport');
        if (focusRect.right > window.innerWidth + 0.5) viewportClipped.push('right-viewport');
        return {
            tag: el.tagName,
            href: el.getAttribute('href') || '',
            text: (el.innerText || '').replace(/\\s+/g, ' ').trim(),
            boxShadow: style.boxShadow,
            outlineStyle: style.outlineStyle,
            outlineWidth: outlineWidth,
            clippedEdges: [...new Set(clippedEdges)],
            viewportClipped: viewportClipped,
            insideAriaHidden: Boolean(el.closest('[aria-hidden="true"]')),
        };
    }""")
    handle = page.evaluate_handle('() => document.activeElement')
    object_id = cdp.send('Runtime.evaluate', {
        'expression': 'document.activeElement',
        'returnByValue': False,
    })['result']['objectId']
    ax = cdp.send('Accessibility.getPartialAXTree', {
        'objectId': object_id,
        'fetchRelatives': False,
    })
    handle.dispose()
    nodes = ax.get('nodes') or []
    ax_name = nodes[0].get('name', {}).get('value', '') if nodes else ''
    info['axName'] = ' '.join(ax_name.split())
    return info


def _tab_until_locator(page, cdp, stop_locator, card_selector, max_tabs=80):
    """Press Tab repeatedly until focus lands on stop_locator, recording each card stop."""
    stops = []
    for _ in range(max_tabs):
        page.keyboard.press('Tab')
        reached_stop = stop_locator.evaluate('el => el === document.activeElement')
        if reached_stop:
            return stops
        card_index = page.evaluate("""(sel) => {
            const el = document.activeElement;
            const cards = Array.from(document.querySelectorAll(sel));
            return cards.findIndex(card => card.contains(el));
        }""", card_selector)
        assert card_index >= 0, 'Tab focus left the card grid before reaching expected stop'
        entry = _active_link_info(page, cdp)
        entry['cardIndex'] = card_index
        stops.append(entry)
    raise AssertionError('Exceeded max_tabs without reaching stop_locator')


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_home_project_cards_tab_order_and_names(project_cards_page, width):
    page = project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + '/').ok
    cdp = page.context.new_cdp_session(page)

    featured = [p for p in site.load_projects() if p.get('featured')]
    page.get_by_role('link', name='Learn more about me').focus()
    stop = page.get_by_role('link', name='All Case Studies & Projects')
    card_selector = 'main section:nth-of-type(3) .grid > div'
    stops = _tab_until_locator(page, cdp, stop, card_selector)

    expected_per_card = []
    for project in featured:
        card_expected = []
        if project.get('github_url'):
            card_expected.append((project['github_url'], 'Code', f"Code: {project['title']}"))
        if project.get('demo_url'):
            card_expected.append((project['demo_url'], 'Live site', f"Live site: {project['title']}"))
        if project.get('paper_url'):
            card_expected.append((project['paper_url'], 'Paper', f"Paper: {project['title']}"))
        if project.get('case_study'):
            card_expected.append((
                f"/projects/{project['slug']}",
                'Case study',
                f"Case study: {project['title']}",
            ))
        elif project.get('slug'):
            card_expected.append((
                f"/projects/{project['slug']}",
                'Project details',
                f"Project details: {project['title']}",
            ))
        expected_per_card.append(card_expected)

    assert len(stops) == sum(len(items) for items in expected_per_card) == 12
    flat_expected = [
        (card_idx, href, visible, ax_name)
        for card_idx, items in enumerate(expected_per_card)
        for href, visible, ax_name in items
    ]
    for stop_info, (card_idx, href, visible, ax_name) in zip(stops, flat_expected):
        assert stop_info['cardIndex'] == card_idx
        assert stop_info['href'] == href
        assert stop_info['text'] == visible
        assert stop_info['axName'] == ax_name
        assert stop_info['axName'].startswith(stop_info['text'])
        assert not stop_info['insideAriaHidden']


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_projects_page_cards_tab_order_and_names(project_cards_page, width):
    page = project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + '/projects').ok
    cdp = page.context.new_cdp_session(page)

    projects_list = site.load_projects()
    case_studies = [p for p in projects_list if p.get('case_study')]
    other_projects = [p for p in projects_list if not p.get('case_study')]

    # Case Studies cards
    page.locator('#strength-agents a').last.focus()
    first_other_link = page.locator('main section:nth-of-type(4) h3 a').first
    cs_stops = _tab_until_locator(page, cdp, first_other_link, 'main section:nth-of-type(3) article')

    expected_cs = []
    for project in case_studies:
        items = [(
            f"/projects/{project['slug']}",
            'Read the case study',
            f"Read the case study: {project['title']}",
        )]
        if project.get('github_url'):
            items.append((project['github_url'], 'Code', f"Code: {project['title']}"))
        if project.get('demo_url'):
            items.append((project['demo_url'], 'Live site', f"Live site: {project['title']}"))
        expected_cs.append(items)

    assert len(cs_stops) == sum(len(items) for items in expected_cs)
    for stop_info, (card_idx, href, visible, ax_name) in zip(
        cs_stops,
        [(i, h, v, n) for i, items in enumerate(expected_cs) for h, v, n in items],
    ):
        assert stop_info['cardIndex'] == card_idx
        assert stop_info['href'] == href
        assert stop_info['text'] == visible
        assert stop_info['axName'] == ax_name
        assert stop_info['axName'].startswith(stop_info['text'])
        assert not stop_info['insideAriaHidden']

    # More Projects cards (first_other_link is already focused!)
    first_info = _active_link_info(page, cdp)
    first_info['cardIndex'] = 0
    stop_cta = page.get_by_role('link', name='Get In Touch')
    other_stops = [first_info] + _tab_until_locator(
        page, cdp, stop_cta, 'main section:nth-of-type(4) .grid > div',
    )

    expected_other = []
    for project in other_projects:
        items = [(f"/projects/{project['slug']}", project['title'], project['title'])]
        if project.get('github_url'):
            items.append((project['github_url'], 'Code', f"Code: {project['title']}"))
        if project.get('demo_url'):
            items.append((project['demo_url'], 'Live site', f"Live site: {project['title']}"))
        if project.get('paper_url'):
            items.append((project['paper_url'], 'Paper', f"Paper: {project['title']}"))
        if project.get('blog_url'):
            items.append((project['blog_url'], 'Article', f"Article: {project['title']}"))
        expected_other.append(items)

    assert len(other_stops) == sum(len(items) for items in expected_other)
    assert len(cs_stops) + len(other_stops) == 24
    for stop_info, (card_idx, href, visible, ax_name) in zip(
        other_stops,
        [(i, h, v, n) for i, items in enumerate(expected_other) for h, v, n in items],
    ):
        assert stop_info['cardIndex'] == card_idx
        assert stop_info['href'] == href
        assert stop_info['text'] == visible
        assert stop_info['axName'] == ax_name
        assert stop_info['axName'].startswith(stop_info['text'])
        assert not stop_info['insideAriaHidden']


def test_featured_non_case_study_card_tab_order_and_name(project_cards_page, tmp_path, monkeypatch):
    import json

    projects_path = tmp_path / 'projects.json'
    projects_path.write_text(json.dumps([{
        'slug': 'sample-tool',
        'title': 'Sample Tool',
        'description': 'A featured project without a case study or banner image.',
        'tags': ['Python'],
        'featured': True,
        'demo_url': 'https://example.com/sample-tool',
    }]), encoding='utf-8')
    monkeypatch.setattr(site, 'PROJECTS_FILE', str(projects_path))

    page = project_cards_page
    page.set_viewport_size({'width': 390, 'height': 800})
    assert page.goto(ORIGIN + '/').ok
    cdp = page.context.new_cdp_session(page)

    page.get_by_role('link', name='Learn more about me').focus()
    stop = page.get_by_role('link', name='All Case Studies & Projects')
    stops = _tab_until_locator(page, cdp, stop, 'main section:nth-of-type(3) .grid > div')

    assert [(s['href'], s['text'], s['axName']) for s in stops] == [
        ('https://example.com/sample-tool', 'Live site', 'Live site: Sample Tool'),
        ('/projects/sample-tool', 'Project details', 'Project details: Sample Tool'),
    ]
    assert all(s['axName'].startswith(s['text']) and not s['insideAriaHidden'] for s in stops)


@pytest.mark.parametrize('path', ['/', '/projects'])
@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_project_card_links_have_visible_unclipped_focus(project_cards_page, path, width):
    page = project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path).ok
    cdp = page.context.new_cdp_session(page)

    if path == '/':
        before_anchor = page.get_by_role('link', name='Learn more about me')
        after_anchor = page.get_by_role('link', name='All Case Studies & Projects')
        card_selector = 'main section:nth-of-type(3) .grid > div'
    else:
        before_anchor = page.locator('#strength-agents a').last
        after_anchor = page.get_by_role('link', name='Get In Touch')
        card_selector = 'main section:nth-of-type(3) article, main section:nth-of-type(4) .grid > div'

    def assert_visible_focus(info, direction, forced_colors):
        assert info['clippedEdges'] == [], (
            f"{path} ({width}px, {direction}, forced_colors={forced_colors}) "
            f"{info['axName']} clipped by overflow ancestor: {info['clippedEdges']}"
        )
        assert info['viewportClipped'] == [], (
            f"{path} ({width}px, {direction}, forced_colors={forced_colors}) "
            f"{info['axName']} obscured or clipped at viewport/header: {info['viewportClipped']}"
        )
        if forced_colors == 'none':
            assert info['boxShadow'] != 'none', f"Missing focus ring on {info['axName']}"
        else:
            assert info['outlineStyle'] == 'solid'
            assert info['outlineWidth'] >= 2.0

    for forced_colors in ('none', 'active'):
        page.emulate_media(forced_colors=forced_colors)

        # Forward Tab from before the project card section through every card link
        before_anchor.focus()
        forward_count = 0
        for _ in range(80):
            page.keyboard.press('Tab')
            if after_anchor.evaluate('el => el === document.activeElement'):
                break
            in_card = page.evaluate(
                '(sel) => Array.from(document.querySelectorAll(sel)).some(c => c.contains(document.activeElement))',
                card_selector,
            )
            assert in_card, f'Forward Tab left card section unexpectedly on {path}'
            assert_visible_focus(_active_link_info(page, cdp), 'Tab', forced_colors)
            forward_count += 1
        assert forward_count > 0

        # Backward Shift+Tab from after the project card section back through every card link
        after_anchor.focus()
        backward_count = 0
        for _ in range(80):
            page.keyboard.press('Shift+Tab')
            if before_anchor.evaluate('el => el === document.activeElement'):
                break
            in_card = page.evaluate(
                '(sel) => Array.from(document.querySelectorAll(sel)).some(c => c.contains(document.activeElement))',
                card_selector,
            )
            assert in_card, f'Shift+Tab left card section unexpectedly on {path}'
            assert_visible_focus(_active_link_info(page, cdp), 'Shift+Tab', forced_colors)
            backward_count += 1
        assert backward_count == forward_count


def _drag_select_element(page, locator):
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    assert box is not None
    y = box['y'] + min(10, box['height'] / 2)
    page.mouse.move(box['x'] + 4, y)
    page.mouse.down()
    page.mouse.move(box['x'] + min(box['width'] - 4, 140), y, steps=6)
    page.mouse.up()
    return page.evaluate('() => window.getSelection().toString().trim()')


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_project_cards_preserve_text_selection_and_pointer_actions(project_cards_page, width):
    page = project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})

    # Home page: heading, summary, and tech tags selectable; inert card padding stays inert
    assert page.goto(ORIGIN + '/').ok
    first_home_card = page.locator('main section:nth-of-type(3) .grid > div').first
    assert _drag_select_element(page, first_home_card.locator('h3'))
    assert _drag_select_element(page, first_home_card.locator('p'))
    assert _drag_select_element(page, first_home_card.locator('span.rounded-full').first)
    assert urlsplit(page.url).path == '/'

    # Clicking inert card padding does not navigate
    card_box = first_home_card.bounding_box()
    page.mouse.click(card_box['x'] + 6, card_box['y'] + card_box['height'] - 6)
    assert urlsplit(page.url).path == '/'

    # Clicking the single Case study link navigates to the project detail page
    first_home_card.get_by_role('link', name='Case study: AstroAI: Social Publishing That Never Double-Posts').click()
    expect(page).to_have_url(ORIGIN + '/projects/astroai-at-most-once-publishing')

    # Projects page: Case Studies timeline/summary/description selectable; secondary links stay distinct
    assert page.goto(ORIGIN + '/projects').ok
    first_cs = page.locator('main section:nth-of-type(3) article').first
    assert _drag_select_element(page, first_cs.get_by_text('August to October 2026'))
    assert _drag_select_element(page, first_cs.locator('p').nth(0))
    assert _drag_select_element(page, first_cs.locator('p').nth(1))
    assert urlsplit(page.url).path == '/projects'

    # Secondary Live site link inside Case Study card stays hit-testable above any stretched link
    cs_live_link = first_cs.get_by_role(
        'link', name='Live site: AstroAI: Social Publishing That Never Double-Posts',
    )
    cs_live_link.scroll_into_view_if_needed()
    live_box = cs_live_link.bounding_box()
    live_hit_href = page.evaluate(
        '([x, y]) => document.elementFromPoint(x, y)?.closest("a")?.getAttribute("href")',
        [live_box['x'] + live_box['width'] / 2, live_box['y'] + live_box['height'] / 2],
    )
    assert live_hit_href == 'https://myastrologyinsights.com'

    # More Projects: description and tech tags selectable
    first_other = page.locator('main section:nth-of-type(4) .grid > div').first
    assert _drag_select_element(page, first_other.locator('p'))
    assert _drag_select_element(page, first_other.locator('span.rounded-full').first)
    assert urlsplit(page.url).path == '/projects'

    # Clicking distinct secondary link (Article) navigates to its blog post
    page.get_by_role('link', name='Article: AI Agent Orchestration').click()
    expect(page).to_have_url(ORIGIN + '/blog/ai-coding-agents-real-projects')

    # Clicking More Projects title link navigates to its detail page
    assert page.goto(ORIGIN + '/projects').ok
    page.get_by_role('link', name='Astrology Insights', exact=True).click()
    expect(page).to_have_url(ORIGIN + '/projects/astrology-insights')


def _assert_not_focused_inside_aria_hidden(page, context_label):
    state = page.evaluate("""() => {
        const el = document.activeElement;
        return {
            tag: el ? el.tagName : null,
            insideAriaHidden: Boolean(el && el.closest('[aria-hidden="true"]')),
        };
    }""")
    assert not state['insideAriaHidden'], f'{context_label} focused an aria-hidden element: {state}'


def _scroll_below_nav(page, locator, *, align='center'):
    """Move pointer off cards and scroll locator into view clear of the fixed navbar."""
    page.mouse.move(0, 0)
    locator.evaluate(
        """(el, align) => {
            const nav = document.querySelector('nav');
            const navBottom = nav ? nav.getBoundingClientRect().bottom : 0;
            const rect = el.getBoundingClientRect();
            if (align === 'top') {
                window.scrollBy(0, rect.top - navBottom - 16);
            } else if (align === 'bottom') {
                window.scrollBy(0, rect.bottom - window.innerHeight + 16);
            } else {
                const targetTop = navBottom + (window.innerHeight - navBottom - rect.height) / 2;
                window.scrollBy(0, rect.top - Math.max(navBottom + 16, targetTop));
            }
        }""",
        align,
    )


def _assert_pointer_target_navigates(page, locator, expected_path):
    """Verify hit-testing, modified/middle/right clicks without aria-hidden focus, and left-click navigation."""
    start_path = urlsplit(page.url).path
    _scroll_below_nav(page, locator, align='center')
    rect = locator.evaluate("""el => {
        const rects = el.getClientRects();
        const r = rects.length ? rects[0] : el.getBoundingClientRect();
        return {x: r.left, y: r.top, width: r.width, height: r.height};
    }""")
    assert rect['width'] > 0 and rect['height'] > 0
    cx = rect['x'] + rect['width'] / 2
    cy = rect['y'] + rect['height'] / 2

    hit = page.evaluate(
        '([x, y]) => { const el = document.elementFromPoint(x, y); const link = el?.closest("a"); '
        'return {href: link?.getAttribute("href") || null, '
        'insideAriaHidden: Boolean(link && link.closest(\'[aria-hidden="true"]\'))}; }',
        [cx, cy],
    )
    assert hit['href'] == expected_path, f'Expected link hit to {expected_path} at ({cx}, {cy}), got {hit}'
    assert not hit['insideAriaHidden'], f'Hit link inside aria-hidden at ({cx}, {cy}): {hit}'

    # Right-click must stay on page and never focus an aria-hidden element
    page.evaluate('() => document.activeElement?.blur()')
    page.mouse.click(cx, cy, button='right')
    _assert_not_focused_inside_aria_hidden(page, f'right-click on {expected_path}')
    assert urlsplit(page.url).path == start_path

    # Cmd-click (macOS) / Ctrl-click (Linux/Windows) opens destination in a new tab
    primary_mod = 'Meta' if sys.platform == 'darwin' else 'Control'
    secondary_mod = 'Control' if sys.platform == 'darwin' else 'Meta'

    page.evaluate('() => document.activeElement?.blur()')
    with page.context.expect_page(timeout=3000) as new_page_info:
        page.keyboard.down(primary_mod)
        try:
            page.mouse.click(cx, cy)
        finally:
            page.keyboard.up(primary_mod)
    popup = new_page_info.value
    expect(popup).to_have_url(ORIGIN + expected_path)
    popup.close()
    _assert_not_focused_inside_aria_hidden(page, f'{primary_mod}-click on {expected_path}')
    assert urlsplit(page.url).path == start_path

    # Secondary modifier (Ctrl on macOS, Meta on Linux/Windows) must never focus an aria-hidden element
    page.evaluate('() => document.activeElement?.blur()')
    page.keyboard.down(secondary_mod)
    try:
        page.mouse.move(cx, cy)
        page.mouse.down()
        try:
            _assert_not_focused_inside_aria_hidden(page, f'{secondary_mod}-mousedown on {expected_path}')
        finally:
            page.mouse.up()
    finally:
        page.keyboard.up(secondary_mod)
    if urlsplit(page.url).path != start_path:
        assert page.goto(ORIGIN + start_path).ok

    # Middle-click opens destination in a new tab without focusing an aria-hidden element
    page.evaluate('() => document.activeElement?.blur()')
    with page.context.expect_page(timeout=3000) as mid_page_info:
        page.mouse.click(cx, cy, button='middle')
    mid_popup = mid_page_info.value
    expect(mid_popup).to_have_url(ORIGIN + expected_path)
    mid_popup.close()
    _assert_not_focused_inside_aria_hidden(page, f'middle-click on {expected_path}')
    assert urlsplit(page.url).path == start_path

    # Ordinary left mouse-down must never focus an aria-hidden element, and releasing navigates
    page.evaluate('() => document.activeElement?.blur()')
    page.mouse.move(cx, cy)
    page.mouse.down()
    try:
        _assert_not_focused_inside_aria_hidden(page, f'left-mousedown on {expected_path}')
    finally:
        page.mouse.up()
    expect(page).to_have_url(ORIGIN + expected_path)


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_project_card_banners_and_titles_navigate_with_pointer(project_cards_page, width):
    page = project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})

    # Home page: AstroAI metric banner navigates
    assert page.goto(ORIGIN + '/').ok
    first_home_card = page.locator('main section:nth-of-type(3) .grid > div').first
    _assert_pointer_target_navigates(
        page,
        first_home_card.locator('.h-48'),
        '/projects/astroai-at-most-once-publishing',
    )

    # Home page: J.T. Worldteacher image banner navigates via pure-CSS stretched link
    assert page.goto(ORIGIN + '/').ok
    jt_img = page.locator('main section:nth-of-type(3) .grid > div img[src*="jtworldteacher-feature"]')
    _assert_pointer_target_navigates(
        page,
        jt_img,
        '/projects/jtworldteacher',
    )

    # Projects page: Case Study heading link navigates
    assert page.goto(ORIGIN + '/projects').ok
    astro_cs_heading = page.locator('main section:nth-of-type(3) article h2 a').first
    _assert_pointer_target_navigates(
        page,
        astro_cs_heading,
        '/projects/astroai-at-most-once-publishing',
    )

    # Projects page: More Projects image banner navigates via pure-CSS stretched link
    assert page.goto(ORIGIN + '/projects').ok
    astrology_img = page.locator('main section:nth-of-type(4) .grid > div img[src*="astrology-insights-feature"]')
    _assert_pointer_target_navigates(
        page,
        astrology_img,
        '/projects/astrology-insights',
    )

    # Projects page: More Projects gradient-only banner navigates
    assert page.goto(ORIGIN + '/projects').ok
    agent_banner = page.locator('main section:nth-of-type(4) .grid > div').nth(1).locator('.h-48')
    _assert_pointer_target_navigates(
        page,
        agent_banner,
        '/projects/ai-agent-orchestration',
    )


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
def test_project_card_banners_and_titles_no_js_never_focus_aria_hidden(no_js_project_cards_page, width):
    page = no_js_project_cards_page
    page.set_viewport_size({'width': width, 'height': 800})

    projects_list = site.load_projects()
    featured = [p for p in projects_list if p.get('featured')]
    case_studies = [p for p in projects_list if p.get('case_study')]
    other_projects = [p for p in projects_list if not p.get('case_study')]

    # Home page: all featured banners (image-backed and metric/gradient) with JS disabled
    for idx, project in enumerate(featured):
        assert page.goto(ORIGIN + '/').ok
        card = page.locator('main section:nth-of-type(3) .grid > div').nth(idx)
        banner = card.locator('.h-48')
        _scroll_below_nav(page, banner, align='center')
        banner_box = banner.bounding_box()
        assert banner_box is not None
        below_banner_hit = page.evaluate(
            '([x, y]) => document.elementFromPoint(x, y)?.closest("a")?.getAttribute("href") || null',
            [banner_box['x'] + 10, banner_box['y'] + banner_box['height'] + 8],
        )
        assert below_banner_hit is None, (
            f"Stretched banner on / card {idx} bled into card body padding: {below_banner_hit!r}"
        )
        _assert_pointer_target_navigates(
            page,
            banner,
            f"/projects/{project['slug']}",
        )

    # Projects page: all Case Study headings with JS disabled
    for idx, project in enumerate(case_studies):
        assert page.goto(ORIGIN + '/projects').ok
        heading = page.locator('main section:nth-of-type(3) article').nth(idx).locator('h2 a')
        _assert_pointer_target_navigates(
            page,
            heading,
            f"/projects/{project['slug']}",
        )

    # Projects page: all More Projects banners (image-backed and gradient-only) with JS disabled
    for idx, project in enumerate(other_projects):
        assert page.goto(ORIGIN + '/projects').ok
        card = page.locator('main section:nth-of-type(4) .grid > div').nth(idx)
        banner = card.locator('.h-48')
        _scroll_below_nav(page, banner, align='center')
        banner_box = banner.bounding_box()
        assert banner_box is not None
        below_banner_hit = page.evaluate(
            '([x, y]) => document.elementFromPoint(x, y)?.closest("a")?.getAttribute("href") || null',
            [banner_box['x'] + 10, banner_box['y'] + banner_box['height'] + 8],
        )
        assert below_banner_hit is None, (
            f"Stretched banner on /projects More Projects card {idx} bled into card body padding: {below_banner_hit!r}"
        )
        _assert_pointer_target_navigates(
            page,
            banner,
            f"/projects/{project['slug']}",
        )


@pytest.mark.parametrize('width', [390, 1280], ids=['mobile', 'desktop'])
@pytest.mark.parametrize('js_enabled', [True, False], ids=['js', 'no_js'])
def test_case_study_cards_keep_inert_whitespace_non_clickable(browser, client, width, js_enabled):
    context = browser.new_context(java_script_enabled=js_enabled)

    def serve(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) != ('http', 'site.test'):
            route.abort()
            return
        response = client.get(url.path, query_string=url.query)
        route.fulfill(status=response.status_code, content_type=response.content_type,
                      body=response.data)

    context.route('**/*', serve)
    page = context.new_page()
    try:
        page.set_viewport_size({'width': width, 'height': 800})
        assert page.goto(ORIGIN + '/projects').ok

        case_studies = [p for p in site.load_projects() if p.get('case_study')]
        cards = page.locator('main section:nth-of-type(3) article')
        assert cards.count() == len(case_studies)

        # Clicking inert card whitespace (including 12px from left, 18px above bottom) must not navigate
        for idx in range(len(case_studies)):
            card = cards.nth(idx)
            for align, offsets in (
                ('top', [(10, 10), (-10, 100)]),
                ('bottom', [(12, -18), (-12, -18)]),
            ):
                _scroll_below_nav(page, card, align=align)
                box = card.bounding_box()
                assert box is not None
                for dx, dy in offsets:
                    x = box['x'] + dx if dx >= 0 else box['x'] + box['width'] + dx
                    y = box['y'] + dy if dy >= 0 else box['y'] + box['height'] + dy
                    hit_href = page.evaluate(
                        '([px, py]) => document.elementFromPoint(px, py)?.closest("a")?.getAttribute("href") || null',
                        [x, y],
                    )
                    assert hit_href is None, (
                        f'Inert Case Study card {idx} whitespace at ({x:.1f}, {y:.1f}) '
                        f'(width={width}, js={js_enabled}) hit link {hit_href!r}'
                    )
                    page.mouse.click(x, y)
                    page.wait_for_timeout(50)
                    assert urlsplit(page.url).path == '/projects', (
                        f'Inert Case Study card {idx} whitespace at ({x:.1f}, {y:.1f}) '
                        f'(width={width}, js={js_enabled}) navigated to {page.url}'
                    )

        # Clicking the h2 heading and clicking "Read the case study" both navigate cleanly
        first_slug = case_studies[0]['slug']
        first_title = case_studies[0]['title']

        first_card = cards.first
        first_heading_link = first_card.locator('h2 a')
        _scroll_below_nav(page, first_heading_link, align='center')
        h2_rect = first_heading_link.evaluate("""el => {
            const r = el.getClientRects()[0] || el.getBoundingClientRect();
            return {x: r.left, y: r.top, width: r.width, height: r.height};
        }""")
        page.mouse.click(h2_rect['x'] + h2_rect['width'] / 2, h2_rect['y'] + h2_rect['height'] / 2)
        expect(page).to_have_url(ORIGIN + f'/projects/{first_slug}')

        assert page.goto(ORIGIN + '/projects').ok
        read_link = cards.first.get_by_role('link', name=f'Read the case study: {first_title}')
        _scroll_below_nav(page, read_link, align='center')
        read_link.click()
        expect(page).to_have_url(ORIGIN + f'/projects/{first_slug}')
    finally:
        context.close()
