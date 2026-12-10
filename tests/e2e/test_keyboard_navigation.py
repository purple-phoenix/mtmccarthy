"""Keyboard and pointer behavior of the shared navigation."""
import re
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

ORIGIN = 'http://site.test'
INTEREST_LINKS = ('Chess', 'Jiu Jitsu', 'Strength Training')


@pytest.fixture
def navigation_page(page, client):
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


@pytest.mark.parametrize('path', ['/', '/study/constraint-satisfaction'])
@pytest.mark.parametrize('width', [390, 1280])
def test_skip_link_is_first_and_focuses_main(navigation_page, path, width):
    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path).ok
    skip_link = page.get_by_role('link', name='Skip to main content')
    main = page.get_by_role('main')

    page.keyboard.press('Tab')
    expect(skip_link).to_be_focused(timeout=1000)
    expect(skip_link).to_be_in_viewport()
    page.keyboard.press('Enter')
    expect(main).to_be_focused()
    expect(skip_link).not_to_be_in_viewport()

    page.keyboard.press('Tab')
    next_link = main.get_by_role('link').first
    expect(next_link).to_be_focused()
    expect(next_link).to_be_in_viewport()
    assert next_link.bounding_box()['y'] >= page.locator('nav').first.bounding_box()['height']


@pytest.mark.parametrize('key', ['Enter', 'Space'])
def test_desktop_interests_keyboard_disclosure(navigation_page, key):
    page = navigation_page
    page.set_viewport_size({'width': 1280, 'height': 800})
    assert page.goto(ORIGIN).ok
    toggle = page.get_by_role('button', name='Interests')
    panel = page.locator('#interests-menu')
    blog = page.locator('nav').get_by_role('link', name='Blog', exact=True)

    expect(toggle).to_have_attribute('aria-expanded', 'false', timeout=1000)
    expect(toggle).to_have_attribute('aria-controls', 'interests-menu')
    expect(panel).to_be_hidden()
    toggle.focus()

    page.keyboard.press(key)
    expect(toggle).to_have_attribute('aria-expanded', 'true')
    for name in INTEREST_LINKS:
        page.keyboard.press('Tab')
        expect(panel.get_by_role('link', name=name)).to_be_focused()

    page.keyboard.press('Escape')
    expect(toggle).to_be_focused()
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(panel).to_be_hidden()
    page.keyboard.press('Tab')
    expect(blog).to_be_focused()

    page.keyboard.press('Shift+Tab')
    page.keyboard.press(key)
    for _ in INTEREST_LINKS:
        page.keyboard.press('Tab')
    page.keyboard.press('Tab')
    expect(blog).to_be_focused()
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(panel).to_be_hidden()


def test_desktop_interests_hover_reaches_links_and_can_be_dismissed(navigation_page):
    page = navigation_page
    page.set_viewport_size({'width': 1280, 'height': 800})
    assert page.goto(ORIGIN).ok
    toggle = page.get_by_role('button', name='Interests')
    chess = page.locator('nav').get_by_role('link', name='Chess')
    about = page.locator('nav').get_by_role('link', name='About', exact=True)

    about.focus()
    toggle.hover()
    expect(toggle).to_have_attribute('aria-expanded', 'true', timeout=1000)
    button_box = toggle.bounding_box()
    page.mouse.move(button_box['x'] + 8, button_box['y'] + button_box['height'] + 4)
    chess.hover()
    expect(chess).to_be_visible()

    page.keyboard.press('Escape')
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(chess).to_be_hidden()
    expect(about).to_be_focused()

    toggle.hover()
    expect(chess).to_be_visible()
    page.mouse.move(0, 0)
    expect(chess).to_be_hidden()


def test_desktop_interests_keeps_panel_open_on_internal_pointer_press(navigation_page):
    page = navigation_page
    page.set_viewport_size({'width': 1280, 'height': 800})
    assert page.goto(ORIGIN).ok
    toggle = page.get_by_role('button', name='Interests')
    panel = page.locator('#interests-menu')
    chess = panel.get_by_role('link', name='Chess')

    toggle.click()
    expect(toggle).to_be_focused()
    panel_box = panel.bounding_box()
    page.mouse.click(panel_box['x'] + 8, panel_box['y'] + 4)
    expect(chess).to_be_visible(timeout=1000)

    page.mouse.move(0, 100)
    expect(chess).to_be_visible()
    page.mouse.down()
    expect(panel).to_be_hidden()
    page.mouse.up()


def test_desktop_interests_can_still_be_hovered_if_script_fails(navigation_page):
    page = navigation_page
    page.route('**/interests-menu.js', lambda route: route.abort())
    page.set_viewport_size({'width': 1280, 'height': 800})
    assert page.goto(ORIGIN).ok

    chess = page.locator('nav').get_by_role('link', name='Chess')
    expect(chess).to_be_hidden()
    page.get_by_role('button', name='Interests').hover()
    expect(chess).to_be_visible(timeout=1000)


def _focus_before_first_blog_card(page):
    """Focus the last link before the blog card grid so the next Tab enters card 0."""
    focused = page.evaluate("""() => {
        const grid = document.querySelector('main div.grid');
        let node = grid ? grid.previousElementSibling : null;
        while (node) {
            const links = node.querySelectorAll('a[href]');
            if (links.length) {
                links[links.length - 1].focus();
                return true;
            }
            node = node.previousElementSibling;
        }
        const main = document.querySelector('main');
        if (main) {
            main.focus();
            return true;
        }
        return false;
    }""")
    assert focused


def _focus_style_of(locator):
    return locator.evaluate("""el => {
        const style = getComputedStyle(el);
        return {
            boxShadow: style.boxShadow,
            outlineStyle: style.outlineStyle,
            outlineWidth: parseFloat(style.outlineWidth) || 0,
            outlineColor: style.outlineColor,
        };
    }""")


def _active_focus_snapshot(page):
    return page.evaluate("""() => {
        const el = document.activeElement;
        if (!el || el === document.body) return null;
        const style = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        const article = el.closest('main article');
        const articles = Array.from(document.querySelectorAll('main article'));
        const cardRect = article ? article.getBoundingClientRect() : null;
        return {
            tag: el.tagName.toLowerCase(),
            href: el.getAttribute('href') || '',
            text: (el.innerText || '').trim(),
            inH2: !!el.closest('h2'),
            cardIndex: article ? articles.indexOf(article) : -1,
            boxShadow: style.boxShadow,
            outlineStyle: style.outlineStyle,
            outlineWidth: parseFloat(style.outlineWidth) || 0,
            outlineColor: style.outlineColor,
            rect: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
            cardRect: cardRect ? {x: cardRect.x, y: cardRect.y, width: cardRect.width, height: cardRect.height} : null,
        };
    }""")


def _is_visible_color(css_color):
    value = (css_color or '').strip().lower()
    if not value or value == 'transparent':
        return False
    if value.startswith('rgba(') and value.endswith(')'):
        parts = [part.strip() for part in value[5:-1].split(',')]
        if len(parts) == 4:
            try:
                return float(parts[3]) > 0
            except ValueError:
                return False
    return True


def _has_visible_box_shadow(css_shadow):
    if not css_shadow or css_shadow == 'none':
        return False
    # Split comma-separated shadow layers without splitting inside rgb()/rgba().
    layers = re.split(r',(?![^(]*\))', css_shadow)
    for layer in layers:
        color_match = re.search(r'rgba?\([^)]+\)', layer)
        if not color_match or not _is_visible_color(color_match.group(0)):
            continue
        lengths = [float(val) for val in re.findall(r'(-?\d+(?:\.\d+)?)px', layer)]
        if any(length != 0 for length in lengths):
            return True
    return False


def _has_visible_focus_indicator(focused, unfocused):
    ring_changed = focused['boxShadow'] != unfocused['boxShadow']
    has_visible_ring = ring_changed and _has_visible_box_shadow(focused['boxShadow'])
    outline_changed = (
        focused['outlineStyle'] != unfocused['outlineStyle']
        or focused['outlineWidth'] != unfocused['outlineWidth']
        or focused['outlineColor'] != unfocused['outlineColor']
    )
    has_visible_outline = (
        outline_changed
        and focused['outlineStyle'] != 'none'
        and focused['outlineWidth'] > 0
        and _is_visible_color(focused['outlineColor'])
    )
    return has_visible_ring or has_visible_outline


def _click_element_center(page, locator):
    """Click the visual center of an element so stretched-link overlays receive the hit."""
    locator.evaluate("el => el.scrollIntoView({block: 'center'})")
    box = locator.bounding_box()
    assert box is not None and box['width'] > 0 and box['height'] > 0
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)


@pytest.mark.parametrize('path', ['/blog', '/blog/category/security'])
@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_has_two_distinct_keyboard_stops_and_enter_navigates(navigation_page, path, width):
    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path, wait_until='load').ok

    cards = page.locator('main article')
    assert cards.count() >= 2
    expect(cards.get_by_role('link', name='Read More', exact=False)).to_have_count(0)

    first_card = cards.nth(0)
    second_card = cards.nth(1)
    first_heading_link = first_card.locator('h2 a')
    first_category_link = first_card.locator('a[href^="/blog/category/"]')
    first_article_href = first_heading_link.get_attribute('href')
    first_category_href = first_category_link.get_attribute('href')
    first_title = first_heading_link.inner_text().strip()
    first_category = first_category_link.inner_text().strip()
    unfocused_category = _focus_style_of(first_category_link)
    unfocused_heading = _focus_style_of(first_heading_link)

    _focus_before_first_blog_card(page)

    # Stop 1: category badge link
    page.keyboard.press('Tab')
    expect(first_category_link).to_be_focused()
    stop1 = _active_focus_snapshot(page)
    assert stop1['cardIndex'] == 0
    assert stop1['href'] == first_category_href
    assert stop1['text'] == first_category
    assert stop1['inH2'] is False
    assert _has_visible_focus_indicator(stop1, unfocused_category)

    # Stop 2: heading article link
    page.keyboard.press('Tab')
    expect(first_heading_link).to_be_focused()
    stop2 = _active_focus_snapshot(page)
    assert stop2['cardIndex'] == 0
    assert stop2['href'] == first_article_href
    assert stop2['text'] == first_title
    assert stop2['inH2'] is True
    assert _has_visible_focus_indicator(stop2, unfocused_heading)
    # Focus ring targets the heading box distinctly below the category badge, inside card padding.
    stop1_offset_y = stop1['rect']['y'] - stop1['cardRect']['y']
    stop2_offset_y = stop2['rect']['y'] - stop2['cardRect']['y']
    assert stop1_offset_y > 0 and stop1['rect']['x'] > stop1['cardRect']['x']
    assert stop2_offset_y > stop1_offset_y
    assert stop2['rect']['x'] > stop2['cardRect']['x']
    assert stop2['rect']['width'] < stop2['cardRect']['width']
    assert stop2['rect']['height'] < stop2['cardRect']['height']

    # Next Tab leaves card 0 and lands on card 1's first exposed link (skipping any banner wrapper).
    page.keyboard.press('Tab')
    stop3 = _active_focus_snapshot(page)
    assert stop3['cardIndex'] == 1
    expect(second_card.get_by_role('link').first).to_be_focused()

    # Enter on category link issues a real navigation request (even on the same category page).
    first_category_link.focus()
    with page.expect_request(lambda req: req.is_navigation_request() and urlsplit(req.url).path == first_category_href):
        with page.expect_navigation(wait_until='load'):
            page.keyboard.press('Enter')
    assert urlsplit(page.url).path == first_category_href

    # Enter on heading link navigates to the article.
    assert page.goto(ORIGIN + path, wait_until='load').ok
    first_card.locator('h2 a').focus()
    with page.expect_navigation(wait_until='load'):
        page.keyboard.press('Enter')
    assert urlsplit(page.url).path == first_article_href


@pytest.mark.parametrize('path', ['/blog', '/blog/category/testing'])
@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_pointer_hits_reach_article_and_category(navigation_page, make_post, path, width):
    make_post('image-backed-post', title='Image Backed Post', date='2024-05-02',
              image_url='/static/images/profile.jpg', category='Testing')
    make_post('image-less-post', title='Image Less Post', date='2024-05-01',
              image_url=None, category='Testing')

    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path, wait_until='load').ok

    cards = page.locator('main article')
    expect(cards).to_have_count(2)
    # Confirm card 0 actually loaded its image and card 1 has no image element.
    loaded_img = cards.nth(0).locator('img')
    expect(loaded_img).to_be_visible()
    assert loaded_img.evaluate('img => img.complete && img.naturalWidth > 0')
    expect(cards.nth(1).locator('img')).to_have_count(0)

    expected_cards = [
        (0, '/blog/image-backed-post', '/blog/category/testing'),
        (1, '/blog/image-less-post', '/blog/category/testing'),
    ]
    for card_index, article_href, category_href in expected_cards:
        # Drag-selecting the excerpt stays on the list page and selects excerpt text.
        assert page.goto(ORIGIN + path, wait_until='load').ok
        card = page.locator('main article').nth(card_index)
        excerpt = card.locator('p')
        excerpt.evaluate("el => el.scrollIntoView({block: 'center'})")
        excerpt_box = excerpt.bounding_box()
        assert excerpt_box is not None and excerpt_box['width'] > 20
        drag_y = excerpt_box['y'] + min(12, excerpt_box['height'] / 2)
        page.mouse.move(excerpt_box['x'] + 4, drag_y)
        page.mouse.down()
        page.mouse.move(excerpt_box['x'] + min(120, excerpt_box['width'] - 4), drag_y, steps=5)
        page.mouse.up()
        selected_text = page.evaluate('() => window.getSelection().toString().trim()')
        assert selected_text != ''
        assert urlsplit(page.url).path == path

        # Clicking the top image / gradient banner reaches the article.
        banner = card.locator('div.h-48')
        with page.expect_navigation(wait_until='load'):
            _click_element_center(page, banner)
        assert urlsplit(page.url).path == article_href

        # Clicking the visible Read More cue reaches the article.
        assert page.goto(ORIGIN + path, wait_until='load').ok
        card = page.locator('main article').nth(card_index)
        read_more = card.get_by_text('Read More →')
        with page.expect_navigation(wait_until='load'):
            _click_element_center(page, read_more)
        assert urlsplit(page.url).path == article_href

        # Clicking the category badge reaches the category page (not hijacked by overlay).
        assert page.goto(ORIGIN + path, wait_until='load').ok
        card = page.locator('main article').nth(card_index)
        category_link = card.locator('a[href^="/blog/category/"]')
        category_link.evaluate("el => el.scrollIntoView({block: 'center'})")
        with page.expect_request(lambda req: req.is_navigation_request() and urlsplit(req.url).path == category_href):
            with page.expect_navigation(wait_until='load'):
                category_link.click()
        assert urlsplit(page.url).path == category_href


@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_variants_missing_broken_image_and_no_category(navigation_page, make_post, width):
    make_post('normal-card', title='Normal Card', date='2024-05-04',
              image_url='/static/images/profile.jpg', category='Testing')
    make_post('missing-image-card', title='Missing Image Card', date='2024-05-03',
              image_url=None, category='Testing')
    make_post('broken-image-card', title='Broken Image Card', date='2024-05-02',
              image_url='/static/images/does-not-exist.png', category='Testing')
    make_post('no-category-card', title='No Category Card', date='2024-05-01',
              image_url=None, category=None)

    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + '/blog', wait_until='load').ok

    cards = page.locator('main article')
    expect(cards).to_have_count(4)
    expect(cards.get_by_role('link', name='Read More', exact=False)).to_have_count(0)

    # Confirm the broken image fails to load and is hidden by onerror.
    broken_img = cards.nth(2).locator('img')
    expect(broken_img).to_be_hidden()
    assert broken_img.evaluate('img => img.naturalWidth') == 0

    # Tab across all 4 cards and confirm exact stops and non-empty link names.
    _focus_before_first_blog_card(page)
    stops_by_card = {0: [], 1: [], 2: [], 3: []}
    for _ in range(7):
        page.keyboard.press('Tab')
        snap = _active_focus_snapshot(page)
        assert snap is not None and snap['cardIndex'] in stops_by_card
        assert snap['text'] != ''
        stops_by_card[snap['cardIndex']].append((snap['href'], snap['text'], snap['inH2']))

    assert stops_by_card == {
        0: [('/blog/category/testing', 'Testing', False), ('/blog/normal-card', 'Normal Card', True)],
        1: [('/blog/category/testing', 'Testing', False), ('/blog/missing-image-card', 'Missing Image Card', True)],
        2: [('/blog/category/testing', 'Testing', False), ('/blog/broken-image-card', 'Broken Image Card', True)],
        3: [('/blog/no-category-card', 'No Category Card', True)],
    }

    # Next Tab exits card 3 (into the footer).
    page.keyboard.press('Tab')
    after_cards = _active_focus_snapshot(page)
    assert after_cards['cardIndex'] == -1

    # Pointer hits on the broken-image banner and no-category Read More still open the article.
    with page.expect_navigation(wait_until='load'):
        _click_element_center(page, cards.nth(2).locator('div.h-48'))
    assert urlsplit(page.url).path == '/blog/broken-image-card'

    assert page.goto(ORIGIN + '/blog', wait_until='load').ok
    with page.expect_navigation(wait_until='load'):
        _click_element_center(page, page.locator('main article').nth(3).get_by_text('Read More →'))
    assert urlsplit(page.url).path == '/blog/no-category-card'


@pytest.mark.parametrize('path', ['/blog', '/blog/category/testing'])
@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_banner_image_secondary_click_hits_image_element(navigation_page, make_post, path, width):
    make_post('image-backed-post', title='Image Backed Post', date='2024-05-02',
              image_url='/static/images/profile.jpg', category='Testing')

    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path, wait_until='load').ok

    card = page.locator('main article').first
    banner_img = card.locator('div.h-48 img')
    expect(banner_img).to_be_visible()
    assert banner_img.evaluate('img => img.complete && img.naturalWidth > 0')

    banner_img.evaluate("el => el.scrollIntoView({block: 'center'})")
    box = banner_img.bounding_box()
    assert box is not None and box['width'] > 0 and box['height'] > 0
    cx = box['x'] + box['width'] / 2
    cy = box['y'] + box['height'] / 2

    page.evaluate("""() => {
        window.__lastContextTarget = null;
        document.addEventListener('contextmenu', event => {
            event.preventDefault();
            const target = event.target;
            const link = target && target.closest ? target.closest('a') : null;
            window.__lastContextTarget = {
                tag: target ? target.tagName.toLowerCase() : null,
                src: target && target.getAttribute ? target.getAttribute('src') : null,
                linkHref: link ? link.getAttribute('href') : null,
            };
        }, {capture: true, once: true});
    }""")

    hit_tag = page.evaluate("""([x, y]) => {
        const el = document.elementFromPoint(x, y);
        return el ? el.tagName.toLowerCase() : null;
    }""", [cx, cy])
    page.mouse.click(cx, cy, button='right')
    target_info = page.evaluate('() => window.__lastContextTarget')

    assert hit_tag == 'img'
    assert target_info == {
        'tag': 'img',
        'src': '/static/images/profile.jpg',
        'linkHref': '/blog/image-backed-post',
    }
    # Exposed accessible links remain only the category badge and article heading.
    expect(card.get_by_role('link')).to_have_count(2)


def _card_ax_links(page, card_locator):
    """Return all non-ignored link nodes and their accessible names in a card's Chromium AX tree."""
    card_locator.evaluate("el => el.setAttribute('data-ax-probe', 'target')")
    cdp = page.context.new_cdp_session(page)
    try:
        cdp.send('Accessibility.enable')
        evaluated = cdp.send('Runtime.evaluate', {
            'expression': "document.querySelector('[data-ax-probe=\"target\"]')",
        })
        object_id = evaluated['result']['objectId']
        response = cdp.send('Accessibility.queryAXTree', {
            'objectId': object_id,
            'role': 'link',
        })
        links = []
        for node in response.get('nodes', []):
            if node.get('ignored'):
                continue
            role = (node.get('role') or {}).get('value')
            if role != 'link':
                continue
            name = ((node.get('name') or {}).get('value') or '').strip()
            links.append({'role': role, 'name': name})
        return links
    finally:
        cdp.detach()
        card_locator.evaluate("el => el.removeAttribute('data-ax-probe')")


@pytest.mark.parametrize('path', ['/blog', '/blog/category/security'])
@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_banner_cmd_click_exposes_no_unnamed_link(navigation_page, path, width):
    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path, wait_until='load').ok

    card = page.locator('main article:has(div.h-48 img)').first
    banner_img = card.locator('div.h-48 img')
    expect(banner_img).to_be_visible()
    assert banner_img.evaluate('img => img.complete && img.naturalWidth > 0')
    article_href = card.locator('h2 a').get_attribute('href')

    banner_img.evaluate("el => el.scrollIntoView({block: 'center'})")
    box = banner_img.bounding_box()
    assert box is not None and box['width'] > 0 and box['height'] > 0
    cx = box['x'] + box['width'] / 2
    cy = box['y'] + box['height'] / 2

    # Cmd-click on macOS / Ctrl-click on Linux opens the article in a new tab and focuses the banner link.
    with page.context.expect_page() as popup_info:
        page.keyboard.down('ControlOrMeta')
        try:
            page.mouse.click(cx, cy)
        finally:
            page.keyboard.up('ControlOrMeta')
    popup = popup_info.value
    try:
        popup.wait_for_url(ORIGIN + article_href)
        assert urlsplit(popup.url).path == article_href
    finally:
        popup.close()

    assert urlsplit(page.url).path == path
    ax_links = _card_ax_links(page, card)
    assert ax_links
    assert all(link['name'] != '' for link in ax_links), f'Found unnamed link in AX tree: {ax_links}'


@pytest.mark.parametrize('path', ['/blog', '/blog/category/security'])
@pytest.mark.parametrize('width', [390, 1280])
def test_blog_card_date_and_read_time_are_selectable_and_do_not_navigate(navigation_page, path, width):
    page = navigation_page
    page.set_viewport_size({'width': width, 'height': 800})
    assert page.goto(ORIGIN + path, wait_until='load').ok

    card = page.locator('main article').first
    date_span = card.locator('div.p-6 > div.flex').first.locator('span').first
    read_time_span = card.locator('span', has_text='min read').first

    nav_requests = []
    page.on('request', lambda req: nav_requests.append(req.url) if req.is_navigation_request() else None)

    for label, locator in (('date', date_span), ('read time', read_time_span)):
        locator.evaluate("el => el.scrollIntoView({block: 'center'})")
        box = locator.bounding_box()
        assert box is not None and box['width'] > 10 and box['height'] > 0, label
        expected_text = locator.inner_text().strip()
        assert expected_text != '', label

        # Clicking the metadata text must not navigate.
        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        assert urlsplit(page.url).path == path, label
        assert nav_requests == [], (label, nav_requests)

        # Dragging across the metadata text must select text and not navigate.
        page.evaluate('() => window.getSelection().removeAllRanges()')
        drag_y = box['y'] + box['height'] / 2
        page.mouse.move(box['x'] + 2, drag_y)
        page.mouse.down()
        page.mouse.move(box['x'] + box['width'] - 2, drag_y, steps=5)
        page.mouse.up()
        selected = page.evaluate('() => window.getSelection().toString().trim()')
        assert selected != '' and selected in expected_text, (label, selected, expected_text)
        assert urlsplit(page.url).path == path, label
        assert nav_requests == [], (label, nav_requests)
