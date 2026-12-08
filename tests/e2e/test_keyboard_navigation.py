"""Keyboard and pointer behavior of the shared navigation."""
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

    page.route('**/*', serve)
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
