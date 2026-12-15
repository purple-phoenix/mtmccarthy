"""Controls that show only an icon must work when outside services are blocked,
as an ad blocker, a strict network or an outage at the icon service would do."""
import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


@pytest.fixture
def blocked_page(page, app_server):
    page.route('**/*', lambda route: route.continue_()
               if route.request.url.startswith(app_server) else route.abort())
    page.set_viewport_size({'width': 390, 'height': 800})
    return page


@pytest.mark.parametrize('path', ['/', '/blog', '/resume'])
def test_phone_menu_button_is_visible_and_opens_the_menu(blocked_page, app_server, path):
    page = blocked_page
    assert page.goto(app_server + path).ok
    button = page.get_by_role('button', name='Main menu')
    menu = page.locator('#mobile-menu')
    box = button.bounding_box(timeout=1000)
    assert box['width'] > 10 and box['height'] > 10
    expect(menu).to_be_hidden()

    button.click(timeout=1000)
    expect(button).to_have_attribute('aria-expanded', 'true')
    menu.get_by_role('link', name='About').click()
    expect(page).to_have_url(f'{app_server}/about')


@pytest.mark.parametrize('path', ['/', '/blog', '/resume'])
@pytest.mark.parametrize('name', ['GitHub', 'LinkedIn', 'Email'])
def test_footer_contact_links_are_visible_and_clickable(blocked_page, app_server, path, name):
    page = blocked_page
    assert page.goto(app_server + path).ok
    link = page.get_by_role('contentinfo').get_by_role('link', name=name)
    box = link.bounding_box(timeout=1000)
    assert box['width'] > 10 and box['height'] > 10
    link.click(trial=True, timeout=1000)  # reachable by a tap, without leaving the page
