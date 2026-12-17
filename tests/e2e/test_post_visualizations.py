"""Exercise the interactive diagrams through their published blog routes."""
import re
from collections import Counter

import pytest
from playwright.sync_api import expect

from test_smoke import offline_page  # noqa: F401  (fixture re-export)

pytestmark = pytest.mark.e2e

ASSIGNMENT = re.compile(r'E(\d+) → 🏫 (R\d+|No room), 👤 (P\d+|No proctor)')


def open_post(page, app_server, slug):
    response = page.goto(f'{app_server}/blog/{slug}', wait_until='load')
    assert response.status == 200


def test_max_flow_run_all(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'max-flow-ford-fulkerson')
    viz = page.locator('#max-flow-viz')

    viz.get_by_role('button', name='Run All').click()

    expect(viz.get_by_text('Current Total Flow: 16 / Max Flow: 16')).to_be_visible()
    assert errors == []


def test_min_cut_equals_max_flow(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'min-cut-max-flow-theorem')
    viz = page.locator('#min-cut-viz')

    viz.get_by_role('button', name='Run Max Flow').click()
    viz.get_by_role('button', name='Find Min Cut').click()

    expect(viz.get_by_text('Total Flow: 16 / Max Flow: 16')).to_be_visible()
    expect(viz.get_by_text('16 = Max Flow ✓')).to_be_visible()
    assert errors == []


def test_bloom_filter_finds_true_and_false_positives(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bloom-filters-probabilistic-membership')
    viz = page.locator('#bloom-filter-viz')

    viz.get_by_role('button', name='Seed example words').click()
    for word in ('cat', 'dog', 'bird', 'fish', 'mouse', 'horse', 'sheep'):
        viz.get_by_role('textbox', name='Item to insert or query').fill(word)
        viz.get_by_role('button', name='Query').click()
        expect(viz.get_by_text(f'“{word}” is possibly in the set.')).to_be_visible()
        expect(viz.get_by_text('this is a true positive.')).to_be_visible()

    viz.get_by_role('button', name='Find a false positive').click()
    expect(viz.get_by_text('⚠️ False positive.', exact=True)).to_be_visible()
    expect(viz.get_by_text('but it was never inserted.', exact=False)).to_be_visible()
    assert errors == []



def test_bloom_filter_false_positive_search_on_an_empty_or_sparse_filter(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bloom-filters-probabilistic-membership')
    viz = page.locator('#bloom-filter-viz')
    find = viz.get_by_role('button', name='Find a false positive')
    hint = viz.get_by_text('No false positive among short candidates yet', exact=False)

    viz.get_by_role('button', name='↺ Reset').click()
    find.click()

    expect(hint).to_be_visible()
    expect(viz.get_by_text('0/32', exact=True)).to_be_visible()
    expect(page.get_by_text("can hunt one down for you after you've inserted a few words",
                            exact=False)).to_be_visible()

    # No string of one to three letters shares all three of 'bird''s bits.
    viz.get_by_role('textbox', name='Item to insert or query').fill('bird')
    viz.get_by_role('button', name='+ Insert').click()
    find.click()
    expect(hint).to_be_visible()
    expect(viz.get_by_text('3/32', exact=True)).to_be_visible()

    viz.get_by_role('button', name='Seed example words').click()
    expect(hint).to_have_count(0)
    expect(viz.get_by_text('In the set:', exact=True)).to_be_visible()
    find.click()
    expect(viz.get_by_text('⚠️ False positive.', exact=True)).to_be_visible()

    viz.get_by_role('button', name='↺ Reset').click()
    expect(viz.get_by_text('No items yet', exact=False)).to_be_visible()
    find.click()
    expect(hint).to_be_visible()

    viz.get_by_role('button', name='↺ Reset').click()
    expect(hint).to_have_count(0)
    expect(viz.get_by_text('0/32', exact=True)).to_be_visible()
    assert errors == []


def test_bloom_filter_reports_distinct_positions_when_two_hashes_overlap(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bloom-filters-probabilistic-membership')
    viz = page.locator('#bloom-filter-viz')
    entry = viz.get_by_role('textbox', name='Item to insert or query')
    caption = viz.locator('xpath=preceding-sibling::p[1]')
    expect(caption).not_to_contain_text('3 bits')
    expect(page.get_by_text('two hashes can land on the same bit', exact=False)).to_be_visible()

    entry.fill('ae')
    viz.get_by_role('button', name='Query').click()
    expect(viz.get_by_text('Every checked bit would be 1 if the item had been inserted.',
                           exact=False)).to_be_visible()

    entry.fill('ae')
    viz.get_by_role('button', name='+ Insert').click()
    expect(viz.get_by_text('2/32', exact=True)).to_be_visible()

    entry.fill('ae')
    viz.get_by_role('button', name='Query').click()
    expect(viz.get_by_text(re.compile(r'Every checked bit \(11, 4\) is 1'))).to_be_visible()
    assert errors == []


def test_bloom_filter_keeps_keyboard_focus_across_redraws(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bloom-filters-probabilistic-membership')
    viz = page.locator('#bloom-filter-viz')
    entry = viz.get_by_role('textbox', name='Item to insert or query')
    insert = viz.get_by_role('button', name='+ Insert')
    query = viz.get_by_role('button', name='? Query')
    seed = viz.get_by_role('button', name='Seed example words')
    find = viz.get_by_role('button', name='Find a false positive')
    reset = viz.get_by_role('button', name='↺ Reset')
    chips = viz.get_by_text('In the set:', exact=True).locator('xpath=following-sibling::div[1]/span')
    hint = viz.get_by_text('No false positive among short candidates yet', exact=False)

    # The demo draws itself on load without pulling focus into it.
    expect(entry).to_be_visible()
    assert page.evaluate("!document.getElementById('bloom-filter-viz').contains(document.activeElement)")

    # Enter on an empty box changes nothing and leaves focus where it was.
    entry.focus()
    page.keyboard.press('Enter')
    expect(entry).to_be_focused()
    expect(viz.get_by_text('0/32', exact=True)).to_be_visible()

    # Successive inserts from the keyboard: each Enter clears the box and keeps it focused.
    for count, word in enumerate(('cat', 'dog'), start=1):
        page.keyboard.type(word)
        page.keyboard.press('Enter')
        expect(viz.get_by_text(f'Inserted “{word}”', exact=True)).to_be_visible()
        expect(entry).to_be_focused()
        expect(entry).to_have_value('')
        expect(chips).to_have_count(count)
        expect(viz.get_by_text('0/32', exact=True)).to_have_count(0)

    # Tab to the buttons and use them one after another.
    page.keyboard.type('cat')
    page.keyboard.press('Tab')
    expect(insert).to_be_focused()
    page.keyboard.press('Tab')
    expect(query).to_be_focused()
    page.keyboard.press('Enter')
    expect(viz.get_by_text('“cat” is possibly in the set.', exact=True)).to_be_visible()
    expect(query).to_be_focused()
    expect(chips).to_have_count(2)
    page.keyboard.press('Shift+Tab')
    expect(insert).to_be_focused()
    page.keyboard.press('Shift+Tab')
    expect(entry).to_be_focused()
    page.keyboard.type('owl')
    page.keyboard.press('Tab')
    page.keyboard.press('Space')
    expect(viz.get_by_text('Inserted “owl”', exact=True)).to_be_visible()
    expect(insert).to_be_focused()
    expect(chips).to_have_count(3)

    page.keyboard.press('Tab')
    page.keyboard.press('Tab')
    expect(seed).to_be_focused()
    page.keyboard.press('Enter')
    expect(chips).to_have_count(8)
    expect(seed).to_be_focused()

    page.keyboard.press('Tab')
    expect(find).to_be_focused()
    page.keyboard.press('Enter')
    expect(viz.get_by_text('⚠️ False positive.', exact=True)).to_be_visible()
    expect(find).to_be_focused()

    page.keyboard.press('Tab')
    expect(reset).to_be_focused()
    page.keyboard.press('Enter')
    expect(viz.get_by_text('No items yet', exact=False)).to_be_visible()
    expect(viz.get_by_text('0/32', exact=True)).to_be_visible()
    expect(reset).to_be_focused()

    # The no-result path of the false-positive search keeps focus too.
    page.keyboard.press('Shift+Tab')
    expect(find).to_be_focused()
    page.keyboard.press('Enter')
    expect(hint).to_be_visible()
    expect(find).to_be_focused()
    page.keyboard.press('Shift+Tab')
    expect(seed).to_be_focused()
    page.keyboard.press('Tab')
    page.keyboard.press('Tab')
    expect(reset).to_be_focused()
    page.keyboard.press('Space')
    expect(hint).to_have_count(0)
    expect(reset).to_be_focused()
    assert errors == []


def test_max_flow_reset_round_trip(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'max-flow-ford-fulkerson')
    viz = page.locator('#max-flow-viz')
    step = viz.get_by_role('button', name='Step')
    run_all = viz.get_by_role('button', name='Run All')
    reset = viz.get_by_role('button', name='Reset')
    start = viz.get_by_text('Click Step to find the first BFS augmenting path.', exact=True)

    reset.click()
    expect(viz.get_by_text('Current Total Flow: 0 / Max Flow: 16')).to_be_visible()
    expect(start).to_be_visible()

    run_all.click()
    expect(viz.get_by_text('Current Total Flow: 16 / Max Flow: 16')).to_be_visible()
    expect(step).to_be_disabled()

    reset.click()
    expect(viz.get_by_text('Current Total Flow: 0 / Max Flow: 16')).to_be_visible()
    expect(start).to_be_visible()
    expect(step).to_be_enabled()
    run_all.click()
    expect(viz.get_by_text('Current Total Flow: 16 / Max Flow: 16')).to_be_visible()
    assert errors == []


def test_min_cut_reset_round_trip(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'min-cut-max-flow-theorem')
    viz = page.locator('#min-cut-viz')
    run_max_flow = viz.get_by_role('button', name='Run Max Flow')
    find_cut = viz.get_by_role('button', name='Find Min Cut')
    reset = viz.get_by_role('button', name='Reset')
    start = viz.get_by_text('Run max flow first, then find the min cut.', exact=True)

    reset.click()
    expect(start).to_be_visible()
    expect(find_cut).to_be_disabled()

    run_max_flow.click()
    find_cut.click()
    expect(viz.get_by_text('16 = Max Flow ✓')).to_be_visible()

    reset.click()
    expect(start).to_be_visible()
    expect(viz.get_by_text('16 = Max Flow ✓')).to_have_count(0)
    expect(find_cut).to_be_disabled()
    run_max_flow.click()
    find_cut.click()
    expect(viz.get_by_text('16 = Max Flow ✓')).to_be_visible()
    assert errors == []

def test_astar_compares_heuristic_expansions(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'v-star-perfect-astar-heuristic')
    viz = page.locator('#astar-heuristic-viz')

    viz.get_by_role('button', name='h = V* (perfect)', exact=True).click()
    expect(viz.get_by_text('h = V* (perfect) 17 expanded', exact=True)).to_be_visible()
    expect(viz.get_by_text('A* expanded 17 nodes, all on the 16-step optimal path',
                           exact=False)).to_be_visible()
    expect(viz.get_by_text('zero search', exact=False)).to_have_count(0)

    viz.get_by_role('button', name='h = Manhattan', exact=True).click()
    expect(viz.get_by_text('h = Manhattan 44 expanded', exact=True)).to_be_visible()
    assert errors == []


def test_crystal_fingerprint_threshold_and_reading_window(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bluetooth-crystal-fingerprints')
    viz = page.locator('#crystal-fingerprint-viz')
    slider = viz.get_by_role('slider', name=re.compile('Match threshold'))
    fresh = viz.get_by_role('radio', name=re.compile('Fresh readings'))
    whole_life = viz.get_by_role('radio', name=re.compile('Whole-life averages'))
    status = viz.get_by_role('status')
    wrong_links = status.locator(':scope > div').filter(
        has_text=re.compile('links? to the wrong device'),
    )
    room = viz.get_by_role('img', name=re.compile('^Scatter plot of every simulated address'))
    crowd = viz.get_by_role('img', name=re.compile('^The same plot zoomed in'))
    rates = viz.get_by_role('img', name=re.compile('^Line chart:'))

    def expect_counts(linked, matching_pairs, wrong):
        expect(status.get_by_text(f'{linked} of 14', exact=True)).to_be_visible()
        expect(status.get_by_text(f'{matching_pairs} of 167', exact=True)).to_be_visible()
        expect(wrong_links.get_by_text(str(wrong), exact=True)).to_be_visible()

    expect(fresh).to_be_checked()
    expect(slider).to_have_attribute('aria-valuetext', '2.0 sigma')
    expect_counts(12, 16, 1)
    expect(room).to_be_visible()
    expect(crowd).to_be_visible()
    expect(rates).to_be_visible()

    slider.fill('1')
    expect_counts(6, 7, 0)
    slider.fill('4')
    expect_counts(14, 44, 1)

    slider.fill('2')
    whole_life.check()
    expect(slider).to_have_attribute('aria-valuetext', '2.0 sigma')
    expect_counts(3, 6, 0)
    for scatter in (room, crowd):
        expect(scatter).to_have_accessible_name(re.compile(
            r'3 of 14 true address changes linked, 6 of 167 pairs heard together fall '
            r'within the threshold, 0 wrong links, at a threshold of 2\.0 sigma\.'
        ))

    fresh.check()
    expect_counts(12, 16, 1)
    expect(status.get_by_text(
        '2 matching pairs are from the same phone (mislabelled negatives)', exact=True,
    )).to_be_visible()
    expect(rates.get_by_text('matching pairs', exact=True)).to_be_visible()
    assert errors == []


def test_exam_scheduling_stepper_assigns_all_four_exams(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'max-flow-exam-scheduling')
    viz = page.locator('#exam-scheduling-viz')

    step = viz.get_by_role('button', name='▶ Step', exact=True)
    for _ in range(8):
        step.click()  # Find a path.
        step.click()  # Push one unit of flow.

    expect(step).to_be_disabled()
    expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
    expect(viz.get_by_text('All 4 exams scheduled!', exact=False)).to_be_visible()
    rows = ASSIGNMENT.findall(viz.inner_text())
    assert [exam for exam, _, _ in rows] == ['1', '2', '3', '4']
    assert {room for _, room, _ in rows} == {'R1', 'R2', 'R3', 'R4'}
    assert all(proctor in ('P1', 'P2') for _, _, proctor in rows)
    assert errors == []



def test_astar_new_heuristic_mid_run_replaces_the_old_run(offline_page, app_server):
    page, errors = offline_page
    # The animation is a 35 ms interval, so with real time the Manhattan run
    # could finish before the second click lands. Freeze the page clock while
    # switching, then let both runs' worth of time pass.
    page.clock.install()
    open_post(page, app_server, 'v-star-perfect-astar-heuristic')
    page.clock.pause_at(page.evaluate('Date.now()') + 1000)
    viz = page.locator('#astar-heuristic-viz')

    expect(viz.get_by_text('Pick a heuristic to run A* on the maze.', exact=False)).to_be_visible()
    viz.get_by_role('button', name='h = Manhattan', exact=True).click()
    page.clock.run_for(200)
    viz.get_by_role('button', name='h = V* (perfect)', exact=True).click()
    page.clock.run_for(5000)

    expect(viz.get_by_text('h = V* (perfect) 17 expanded', exact=True)).to_be_visible()
    # The interrupted Manhattan run never finished, so it records no count.
    expect(viz.get_by_text('h = Manhattan —', exact=True)).to_be_visible()
    assert errors == []


def test_crystal_fingerprint_slider_extremes_and_back(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'bluetooth-crystal-fingerprints')
    viz = page.locator('#crystal-fingerprint-viz')
    slider = viz.get_by_role('slider', name=re.compile('Match threshold'))
    status = viz.get_by_role('status')

    for mode, lowest, highest in (
            ('Fresh readings', '2 of 14', '14 of 14'),
            ('Whole-life averages', '1 of 14', '11 of 14')):
        viz.get_by_role('radio', name=re.compile(mode)).check()
        slider.fill('0.5')
        expect(status.get_by_text(lowest, exact=True)).to_be_visible()
        slider.fill('6')
        expect(status.get_by_text(highest, exact=True)).to_be_visible()

    viz.get_by_role('radio', name=re.compile('Fresh readings')).check()
    slider.fill('2')
    expect(slider).to_have_attribute('aria-valuetext', '2.0 sigma')
    expect(status.get_by_text('12 of 14', exact=True)).to_be_visible()
    assert errors == []


def test_exam_scheduling_stepper_reset_round_trip(offline_page, app_server):
    page, errors = offline_page
    open_post(page, app_server, 'max-flow-exam-scheduling')
    viz = page.locator('#exam-scheduling-viz')
    step = viz.get_by_role('button', name='▶ Step', exact=True)
    reset = viz.get_by_role('button', name='↺ Reset', exact=True)
    start = viz.get_by_text('Click Step to find the first BFS augmenting path.', exact=True)

    reset.click()
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(start).to_be_visible()

    viz.get_by_role('button', name='⚡ Run All', exact=True).click()
    expect(viz.get_by_text('Flow: 8 / Target: 8')).to_be_visible()
    expect(step).to_be_disabled()

    reset.click()
    expect(viz.get_by_text('Flow: 0 / Target: 8')).to_be_visible()
    expect(start).to_be_visible()
    expect(step).to_be_enabled()
    step.click()
    expect(start).to_have_count(0)
    assert errors == []

@pytest.mark.parametrize(
    ('exams', 'rooms', 'proctors'),
    [(4, 4, 2), (5, 5, 1), (8, 8, 4), (4, 3, 2), (6, 6, 1), (8, 2, 1)],
)
def test_exam_scheduling_builder_reports_actual_assignments(
        offline_page, app_server, exams, rooms, proctors):
    page, errors = offline_page
    open_post(page, app_server, 'max-flow-exam-scheduling')
    viz = page.locator('#exam-scheduling-builder')

    for slider, value in zip(viz.get_by_role('slider').all(), (exams, rooms, proctors), strict=True):
        slider.fill(str(value))
    viz.get_by_role('button', name='Build & Solve').click()

    feasible = viz.get_by_text('✅ Feasible!', exact=True)
    room_count = min(exams, rooms)
    proctor_count = min(exams, proctors * 5)
    if room_count == proctor_count == exams:
        expect(feasible).to_be_visible()
        expect(viz.get_by_text(f'Max flow = {2 * exams} = 2 × {exams}', exact=False)).to_be_visible()
    else:
        expect(feasible).to_have_count(0)
        expect(viz.get_by_text('❌ Infeasible', exact=True)).to_be_visible()
        expect(viz.get_by_text(
            f'Flow = {room_count + proctor_count} / {2 * exams}', exact=False,
        )).to_be_visible()

    rows = ASSIGNMENT.findall(viz.inner_text())
    assert [int(exam) for exam, _, _ in rows] == list(range(1, exams + 1))
    used_rooms = [room for _, room, _ in rows if room != 'No room']
    proctor_loads = Counter(proctor for _, _, proctor in rows if proctor != 'No proctor')
    assert len(used_rooms) == len(set(used_rooms)) == room_count
    assert all(1 <= int(room[1:]) <= rooms for room in used_rooms)
    assert sum(proctor_loads.values()) == proctor_count
    assert all(1 <= int(proctor[1:]) <= proctors and load <= 5
               for proctor, load in proctor_loads.items())
    if room_count < exams or proctor_count < exams:
        complete = sum(room != 'No room' and proctor != 'No proctor'
                       for _, room, proctor in rows)
        expect(viz.get_by_text(
            f'Only {complete} of {exams} exams fully assigned', exact=False,
        )).to_be_visible()
    assert errors == []
