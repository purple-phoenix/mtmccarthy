"""Browser regressions for keyboard focus and URL fragments in the /travel gallery.

Trip data is synthetic: the /travel response is fetched from the local app and
its #travel-data JSON is swapped for trips with one or several photos, with or
without an album link. Card slugs stay the same, so the server-rendered cards
still open the matching trip. Everything off localhost is stubbed by
offline_page.
"""
import json
import re

import pytest

from test_smoke import offline_page  # noqa: F401  (fixture re-export)

pytestmark = pytest.mark.e2e

ALBUM_URL = 'https://photos.example.test/album'
DATA_RE = re.compile(r'(<script type="application/json" id="travel-data">)(.*?)(</script>)', re.S)

ACTIVE_STATE = """() => {
  const a = document.activeElement;
  const g = document.querySelector('.travel-gallery');
  return {
    inside: !!(g && g.contains(a)),
    visible: !!(a && a.getClientRects().length),
    disabled: !!(a && a.disabled),
    label: a ? (a.getAttribute('aria-label') || a.textContent.trim() || a.tagName) : null,
    id: a ? a.id : null,
  };
}"""


def shape_trips(trips, photos, album):
    shaped = []
    for trip in trips:
        trip = dict(trip)
        trip['photos'] = trip['photos'][:photos]
        trip['album_url'] = ALBUM_URL if album else None
        shaped.append(trip)
    return shaped


def open_travel(page, app_server, photos=3, album=False, fragment='', width=1440):
    """Load /travel with synthetic trip data and wait for the map markers."""
    def handle(route):
        response = route.fetch()
        html = response.text()
        match = DATA_RE.search(html)
        trips = shape_trips(json.loads(match.group(2)), photos, album)
        html = html[:match.start(2)] + json.dumps(trips) + html[match.end(2):]
        route.fulfill(response=response, body=html)

    page.route(app_server + '/travel', handle)
    page.set_viewport_size({'width': width, 'height': 900})
    response = page.goto(app_server + '/travel' + fragment, wait_until='load')
    assert response.status == 200
    page.wait_for_selector('.leaflet-marker-icon')


def active(page):
    return page.evaluate(ACTIVE_STATE)


def assert_focus_in_gallery(page):
    state = active(page)
    assert state['inside'] and state['visible'] and not state['disabled'], state
    return state


def tab_cycle(page, key, presses):
    labels = []
    for _ in range(presses):
        page.keyboard.press(key)
        labels.append(assert_focus_in_gallery(page)['label'])
    return labels


@pytest.mark.parametrize('width', [390, 1440])
def test_focus_moves_off_nav_button_when_it_disables_by_keyboard(offline_page, app_server, width):
    page, errors = offline_page
    open_travel(page, app_server, photos=3, width=width)
    page.locator('[data-trip]').first.focus()
    page.keyboard.press('Enter')

    page.locator('.travel-gallery-next').focus()
    page.keyboard.press('Enter')
    page.keyboard.press('Enter')
    assert page.locator('.travel-gallery-counter').inner_text() == '3 / 3'
    assert assert_focus_in_gallery(page)['label'] == 'Previous photo'

    page.keyboard.press('Enter')
    page.keyboard.press('Enter')
    assert page.locator('.travel-gallery-counter').inner_text() == '1 / 3'
    assert assert_focus_in_gallery(page)['label'] == 'Next photo'

    # Arrow keys still page through photos and never strand focus.
    page.keyboard.press('ArrowRight')
    page.keyboard.press('ArrowRight')
    assert page.locator('.travel-gallery-counter').inner_text() == '3 / 3'
    assert_focus_in_gallery(page)
    page.keyboard.press('ArrowLeft')
    assert page.locator('.travel-gallery-counter').inner_text() == '2 / 3'
    assert errors == []


@pytest.mark.parametrize('width', [390, 1440])
def test_focus_moves_off_nav_button_when_it_disables_by_pointer(offline_page, app_server, width):
    page, errors = offline_page
    open_travel(page, app_server, photos=3, width=width)
    page.locator('[data-trip]').first.click()

    page.locator('.travel-gallery-next').click()
    page.locator('.travel-gallery-next').click()
    assert page.locator('.travel-gallery-counter').inner_text() == '3 / 3'
    assert_focus_in_gallery(page)
    tab_cycle(page, 'Tab', 2)

    page.locator('.travel-gallery-thumbs button').first.click()
    assert page.locator('.travel-gallery-counter').inner_text() == '1 / 3'

    # Clicking the backdrop still closes the gallery.
    page.mouse.click(2, 2)
    assert not page.locator('.travel-gallery').is_visible()
    assert errors == []


@pytest.mark.parametrize('photos,album,expected', [
    (1, False, ['Close gallery']),
    (1, True, ['Close gallery', 'See the full album ↗']),
    (3, False, ['Close gallery', 'Next photo', 'Photo 1 of 3', 'Photo 2 of 3', 'Photo 3 of 3']),
    (3, True, ['Close gallery', 'Next photo', 'Photo 1 of 3', 'Photo 2 of 3', 'Photo 3 of 3',
               'See the full album ↗']),
])
def test_tab_cycles_only_visible_enabled_controls(offline_page, app_server, photos, album, expected):
    page, errors = offline_page
    open_travel(page, app_server, photos=photos, album=album)
    page.locator('[data-trip]').first.focus()
    page.keyboard.press('Enter')
    assert active(page)['label'] == 'Close gallery'

    # Two full laps from the close button, forwards and then back.
    forward = tab_cycle(page, 'Tab', len(expected) * 2)
    assert forward == (expected[1:] + expected[:1]) * 2

    backward = tab_cycle(page, 'Shift+Tab', len(expected) * 2)
    assert backward == list(reversed(expected)) * 2
    assert errors == []


def test_tab_returns_focus_to_gallery_when_it_escaped(offline_page, app_server):
    page, errors = offline_page
    open_travel(page, app_server, photos=3)
    page.locator('[data-trip]').first.click()
    page.evaluate('document.activeElement.blur()')
    page.keyboard.press('Tab')
    assert assert_focus_in_gallery(page)['label'] == 'Close gallery'
    page.evaluate('document.activeElement.blur()')
    page.keyboard.press('Shift+Tab')
    assert assert_focus_in_gallery(page)['label'] == 'Photo 3 of 3'
    assert errors == []


def test_switching_trips_by_hash_keeps_original_opener(offline_page, app_server):
    page, errors = offline_page
    open_travel(page, app_server, photos=3)
    card = page.locator('[data-trip="boston-2024"]')
    card.focus()
    page.keyboard.press('Enter')
    assert 'Boston' in page.locator('#travel-gallery-title').inner_text()

    page.evaluate("location.hash = '#lisbon-2025'")
    page.wait_for_function("document.getElementById('travel-gallery-title').textContent.includes('Lisbon')")
    assert page.locator('.travel-gallery-counter').inner_text() == '1 / 3'
    assert_focus_in_gallery(page)

    page.keyboard.press('Escape')
    assert not page.locator('.travel-gallery').is_visible()
    assert active(page)['id'] == 'trip-boston-2024'
    assert page.evaluate('location.hash') == ''
    assert errors == []


def test_marker_opener_gets_focus_back_after_trip_switch(offline_page, app_server):
    page, errors = offline_page
    open_travel(page, app_server, photos=3)
    marker = page.locator('.leaflet-marker-icon[alt^="Boston"]')
    marker.focus()
    page.keyboard.press('Enter')
    assert 'Boston' in page.locator('#travel-gallery-title').inner_text()
    page.evaluate("location.hash = '#lisbon-2025'")
    page.wait_for_function("document.getElementById('travel-gallery-title').textContent.includes('Lisbon')")
    page.keyboard.press('Escape')
    assert page.evaluate("document.activeElement.getAttribute('alt')").startswith('Boston')
    assert errors == []


@pytest.mark.parametrize('photos,album', [(1, False), (3, True)])
def test_direct_link_close_focuses_that_trips_card(offline_page, app_server, photos, album):
    page, errors = offline_page
    open_travel(page, app_server, photos=photos, album=album, fragment='#lisbon-2025')
    page.locator('.travel-gallery').wait_for(state='visible')
    assert 'Lisbon' in page.locator('#travel-gallery-title').inner_text()
    assert active(page)['label'] == 'Close gallery'
    page.keyboard.press('Escape')
    assert active(page)['id'] == 'trip-lisbon-2025'
    assert errors == []


def test_two_valid_hashes_in_sequence(offline_page, app_server):
    page, errors = offline_page
    open_travel(page, app_server, photos=3, fragment='#boston-2024')
    page.locator('.travel-gallery').wait_for(state='visible')
    assert 'Boston' in page.locator('#travel-gallery-title').inner_text()
    page.evaluate("location.hash = '#lisbon-2025'")
    page.wait_for_function("document.getElementById('travel-gallery-title').textContent.includes('Lisbon')")
    page.locator('.travel-gallery-close').click()
    assert not page.locator('.travel-gallery').is_visible()
    assert active(page)['id'] == 'trip-lisbon-2025'
    assert errors == []


@pytest.mark.parametrize('fragment', [
    '#%E0%A4%A', '#%', '#lisbon%2', '#nowhere', '#constructor', '#__proto__', '#toString',
])
def test_bad_fragment_on_load_is_ignored(offline_page, app_server, fragment):
    page, errors = offline_page
    open_travel(page, app_server, photos=3, fragment=fragment)
    page.wait_for_timeout(100)
    gallery = page.locator('.travel-gallery')
    assert gallery.count() == 0 or not gallery.is_visible()
    # The page still works after the bad fragment.
    page.locator('[data-trip]').first.click()
    assert page.locator('.travel-gallery').is_visible()
    assert errors == []


@pytest.mark.parametrize('fragment', ['#%E0%A4%A', '#nowhere', '#constructor'])
def test_bad_fragment_while_open_keeps_current_trip(offline_page, app_server, fragment):
    page, errors = offline_page
    open_travel(page, app_server, photos=3)
    page.locator('[data-trip="boston-2024"]').click()
    page.evaluate(f"location.hash = {json.dumps(fragment)}")
    page.wait_for_timeout(100)
    assert page.locator('.travel-gallery').is_visible()
    assert 'Boston' in page.locator('#travel-gallery-title').inner_text()
    page.keyboard.press('Escape')
    assert active(page)['id'] == 'trip-boston-2024'
    assert errors == []
