"""Keyboard stops, focus visibility, and pointer behavior on project cards."""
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

    page.route('**/*', serve)
    return page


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

    assert len(stops) == sum(len(items) for items in expected_per_card)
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
    first_other_link = page.locator('main section:nth-of-type(4) a').first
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

    # Home page: metric banner, heading, summary selectable; banner image hit-testable; link navigates
    assert page.goto(ORIGIN + '/').ok
    first_home_card = page.locator('main section:nth-of-type(3) .grid > div').first
    assert _drag_select_element(page, first_home_card.locator('span.text-4xl'))
    assert _drag_select_element(page, first_home_card.locator('h3'))
    assert _drag_select_element(page, first_home_card.locator('p'))
    assert urlsplit(page.url).path == '/'

    # Clicking inert card padding does not navigate
    card_box = first_home_card.bounding_box()
    page.mouse.click(card_box['x'] + 6, card_box['y'] + card_box['height'] - 6)
    assert urlsplit(page.url).path == '/'

    # Image-backed featured card banner hits <img> directly for native right-click image actions
    jt_img = page.locator('main section:nth-of-type(3) .grid > div img').first
    jt_img.scroll_into_view_if_needed()
    img_box = jt_img.bounding_box()
    hit_tag = page.evaluate(
        '([x, y]) => document.elementFromPoint(x, y)?.tagName',
        [img_box['x'] + img_box['width'] / 2, img_box['y'] + img_box['height'] / 2],
    )
    assert hit_tag == 'IMG'
    page.mouse.click(
        img_box['x'] + img_box['width'] / 2,
        img_box['y'] + img_box['height'] / 2,
        button='right',
    )
    assert not page.evaluate('() => Boolean(document.activeElement?.closest("[aria-hidden=\'true\']"))')

    # Clicking the single Case study link navigates to the project detail page
    first_home_card.get_by_role('link', name='Case study: AstroAI: Social Publishing That Never Double-Posts').click()
    expect(page).to_have_url(ORIGIN + '/projects/astroai-at-most-once-publishing')

    # Projects page: Case Studies heading/summary selectable; More Projects description selectable & image hit-testable
    assert page.goto(ORIGIN + '/projects').ok
    first_cs = page.locator('main section:nth-of-type(3) article').first
    assert _drag_select_element(page, first_cs.locator('h2'))
    assert _drag_select_element(page, first_cs.locator('p').first)
    assert urlsplit(page.url).path == '/projects'

    first_other = page.locator('main section:nth-of-type(4) .grid > div').first
    assert _drag_select_element(page, first_other.locator('p'))
    other_img = first_other.locator('img')
    other_img.scroll_into_view_if_needed()
    o_box = other_img.bounding_box()
    hit_tag = page.evaluate(
        '([x, y]) => document.elementFromPoint(x, y)?.tagName',
        [o_box['x'] + o_box['width'] / 2, o_box['y'] + o_box['height'] / 2],
    )
    assert hit_tag == 'IMG'
    page.mouse.click(o_box['x'] + o_box['width'] / 2, o_box['y'] + o_box['height'] / 2, button='right')
    assert not page.evaluate('() => Boolean(document.activeElement?.closest("[aria-hidden=\'true\']"))')

    # Clicking distinct secondary link (Article) navigates to its blog post
    page.get_by_role('link', name='Article: AI Agent Orchestration').click()
    expect(page).to_have_url(ORIGIN + '/blog/ai-coding-agents-real-projects')

    # Clicking More Projects title link navigates to its detail page
    assert page.goto(ORIGIN + '/projects').ok
    page.get_by_role('link', name='Astrology Insights', exact=True).click()
    expect(page).to_have_url(ORIGIN + '/projects/astrology-insights')
