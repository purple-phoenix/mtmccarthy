"""Browser tests for the hiring simulation on the secretary problem posts.

A large run is a chain of zero-delay timers, so these tests wrap
``setTimeout`` before the page's own scripts load and wait until no timer is
left pending. That lets every scheduled batch run out without sleeping, and
does not depend on how the simulation tracks its own state.

The page adds one result by itself when it loads, so each test presses Reset
first.
"""
import random

import pytest
from playwright.sync_api import expect

from test_smoke import offline_page  # noqa: F401  (fixture re-export)

pytestmark = pytest.mark.e2e

POST_PATHS = ['/blog/secretary-problem-hiring', '/blog/secretary-problem-interview']

TRACK_TIMERS = """
(() => {
    const pending = new Set();
    const realSetTimeout = window.setTimeout.bind(window);
    const realClearTimeout = window.clearTimeout.bind(window);
    window.setTimeout = (fn, delay, ...args) => {
        const id = realSetTimeout(() => {
            pending.delete(id);
            fn(...args);
        }, delay);
        pending.add(id);
        return id;
    };
    window.clearTimeout = (id) => {
        pending.delete(id);
        realClearTimeout(id);
    };
    window.__pendingTimers = pending;
})();
"""

# Scores for one scripted simulation of 50 candidates. The first 18 are the
# look-see phase (best score 0.50). Candidates 19 to 24 are interviewed and do
# not beat it, candidate 25 does and is chosen, and 26 to 50 are never reached.
SCRIPTED_SCORES = [0.50] + [0.30] * 17 + [0.10] * 6 + [0.90] + [0.20] * 25

# Candidate 19, the first after the look-see phase, beats the threshold.
FIRST_AFTER_EXPLORE_SCORES = [0.50] + [0.30] * 17 + [0.90] + [0.20] * 31
# Nobody beats the threshold, so candidate 50 is taken and none goes unseen.
NOBODY_BEATS_THRESHOLD_SCORES = [0.50] + [0.30] * 17 + [0.10] * 32


def open_simulation(offline_page, app_server, path=POST_PATHS[0]):
    page, errors = offline_page
    page.add_init_script(TRACK_TIMERS)
    response = page.goto(app_server + path, wait_until='load')
    assert response.status == 200
    page.wait_for_selector('#secretary-problem-viz #reset')
    wait_for_timers(page)
    page.click('#reset')
    wait_for_timers(page)
    assert results_recorded(page) == 0
    return page, errors


def wait_for_timers(page):
    """Let every pending timer run out."""
    page.wait_for_function('window.__pendingTimers.size === 0', timeout=60_000)


def results_recorded(page):
    return page.evaluate('window.secretaryViz.results.length')


def count_shown(page):
    return page.locator('[data-stat="simulations-run"]').inner_text()


@pytest.mark.parametrize('path', POST_PATHS)
def test_caption_matches_simulated_candidate_count(offline_page, app_server, path):
    page, errors = open_simulation(offline_page, app_server, path)
    page.get_by_role('button', name='Run Single Simulation').click()
    wait_for_timers(page)

    viz = page.locator('#secretary-problem-viz')
    candidates = viz.locator('.candidate-card')
    expect(candidates).to_have_count(50)
    caption = viz.locator('xpath=preceding-sibling::p[1]')
    expect(caption).to_contain_text(f'{candidates.count()} candidates')
    assert errors == []


@pytest.mark.parametrize('path', POST_PATHS)
def test_second_press_during_a_large_run_is_ignored(offline_page, app_server, path):
    page, errors = open_simulation(offline_page, app_server, path)

    # The first press runs one batch and schedules the rest, so the second
    # press lands while the run is going.
    in_flight = page.evaluate("""() => {
        document.getElementById('run-100000').click();
        document.getElementById('run-100000').click();
        return window.__pendingTimers.size;
    }""")
    assert in_flight > 0, 'expected the large run to still be going'
    wait_for_timers(page)

    assert results_recorded(page) == 100_000
    assert count_shown(page) == '100,000'
    assert errors == []


def test_run_buttons_are_off_while_a_run_is_going(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)
    run_buttons = ['run-single', 'run-100', 'run-1000', 'run-10000', 'run-100000']

    during = page.evaluate("""(ids) => {
        document.getElementById('run-100000').click();
        const disabled = ids.map((id) => document.getElementById(id).disabled);
        // Presses on every run button during the run must change nothing.
        ids.forEach((id) => document.getElementById(id).click());
        return {disabled, resetDisabled: document.getElementById('reset').disabled};
    }""", run_buttons)
    assert during['disabled'] == [True] * len(run_buttons)
    assert during['resetDisabled'] is False
    wait_for_timers(page)

    assert results_recorded(page) == 100_000
    after = page.evaluate(
        '(ids) => ids.map((id) => document.getElementById(id).disabled)', run_buttons)
    assert after == [False] * len(run_buttons)
    # The buttons work again once the run is over.
    page.click('#run-100')
    wait_for_timers(page)
    assert results_recorded(page) == 100_100
    assert errors == []


def test_reset_stops_a_running_simulation(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)

    rising = page.evaluate("""async () => {
        document.getElementById('run-100000').click();
        const first = window.secretaryViz.results.length;
        // Give the run one more turn so the count is seen to rise.
        await new Promise((resolve) => setTimeout(resolve, 0));
        const second = window.secretaryViz.results.length;
        document.getElementById('reset').click();
        return {first, second, afterReset: window.secretaryViz.results.length};
    }""")
    assert 0 < rising['first'] < rising['second'] < 100_000
    assert rising['afterReset'] == 0
    wait_for_timers(page)

    assert results_recorded(page) == 0
    assert count_shown(page) == '0'
    # Nothing is left to add to the count, and the buttons are live again.
    assert page.evaluate('window.__pendingTimers.size') == 0
    page.click('#run-100')
    wait_for_timers(page)
    assert results_recorded(page) == 100
    assert count_shown(page) == '100'
    assert errors == []


def test_chart_still_draws_after_two_large_runs(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)

    for expected in (100_000, 200_000):
        page.evaluate("document.getElementById('run-100000').click()")
        wait_for_timers(page)
        assert results_recorded(page) == expected

    assert count_shown(page) == '200,000'
    # The chart is drawn from a timer after the last batch; an error there
    # shows up as a page error.
    assert errors == []
    drawn = page.evaluate("""() => {
        const canvas = document.getElementById('rank-chart');
        const pixels = canvas.getContext('2d')
            .getImageData(0, 0, canvas.width, canvas.height).data;
        return pixels.some((value) => value !== 0);
    }""")
    assert drawn, 'expected the rank chart to be drawn'


def test_count_updates_in_place_during_a_run_started_from_zero(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)

    shown = page.evaluate("""() => {
        document.getElementById('run-100000').click();
        const text = (name) => document.querySelector(`[data-stat="${name}"]`).textContent.trim();
        return {
            simulations: text('simulations-run'),
            candidates: text('total-candidates'),
        };
    }""")
    # After the first batch the running count is on the count, not on a
    # neighbouring figure.
    assert shown == {'simulations': '1,000', 'candidates': '50'}
    wait_for_timers(page)
    assert count_shown(page) == '100,000'
    assert errors == []


def test_passed_over_candidates_are_drawn_apart_from_never_seen(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)
    assert len(SCRIPTED_SCORES) == 50

    page.evaluate("""(scores) => {
        const realRandom = Math.random;
        let next = 0;
        Math.random = () => scores[next++];
        try {
            document.getElementById('run-single').click();
        } finally {
            Math.random = realRandom;
        }
    }""", SCRIPTED_SCORES)
    wait_for_timers(page)

    cards = page.evaluate("""() => [...document.querySelectorAll('.candidate-card')].map((card) => {
        const bar = card.querySelector('.candidate-bar');
        const style = getComputedStyle(bar);
        return {
            status: card.dataset.status,
            background: style.backgroundColor,
            border: style.borderTopColor,
            title: bar.title,
        };
    })""")
    statuses = [card['status'] for card in cards]
    assert statuses == (['explored'] * 18 + ['passed_over'] * 6
                        + ['selected'] + ['not_seen'] * 25)

    def looks(status):
        return {(card['background'], card['border'])
                for card in cards if card['status'] == status}

    # Each group is drawn one way, and the interviewed-but-passed-over group
    # does not look like the candidates who were never reached.
    assert len(looks('passed_over')) == 1
    assert len(looks('not_seen')) == 1
    assert looks('passed_over').isdisjoint(looks('not_seen'))
    assert looks('passed_over').isdisjoint(looks('explored'))
    assert looks('passed_over').isdisjoint(looks('selected'))
    assert 'passed over' in cards[18]['title']
    assert 'not seen' in cards[49]['title']
    assert errors == []


def run_single_with_scores(page, scores):
    """Run one simulation whose candidates get these scores, in order."""
    page.evaluate("""(scores) => {
        const realRandom = Math.random;
        let next = 0;
        Math.random = () => scores[next++];
        try {
            document.getElementById('run-single').click();
        } finally {
            Math.random = realRandom;
        }
    }""", scores)
    wait_for_timers(page)


@pytest.mark.parametrize('width', [390, 1280])
def test_phase_labels_sit_over_their_bars(offline_page, app_server, width):
    page, errors = offline_page
    page.set_viewport_size({'width': width, 'height': 800})
    open_simulation(offline_page, app_server)
    # (name, scores, the candidate chosen when the run is scripted)
    runs = [
        ('scripted', SCRIPTED_SCORES, 25),
        ('first after the explore phase', FIRST_AFTER_EXPLORE_SCORES, 19),
        ('nobody beats the threshold', NOBODY_BEATS_THRESHOLD_SCORES, 50),
    ]
    rng = random.Random(24)
    runs += [(f'random {n}', [rng.random() for _ in range(50)], None) for n in range(1, 6)]

    for name, scores, chosen in runs:
        run_single_with_scores(page, scores)
        layout = page.evaluate("""() => {
            const viz = document.querySelector('.candidates-visualization');
            const phaseOf = {explored: 'Explore Phase', passed_over: 'Select Phase',
                             selected: 'Select Phase', not_seen: 'Not Seen'};
            // A label is the outermost element whose whole text is its phase name
            const labels = {};
            viz.querySelectorAll('*').forEach((node) => {
                const text = node.textContent.trim();
                if (Object.values(phaseOf).includes(text)
                        && node.parentElement.textContent.trim() !== text) {
                    const box = node.getBoundingClientRect();
                    labels[text] = {left: box.left, right: box.right};
                }
            });
            const bars = [...viz.querySelectorAll('.candidate-card')].map((card, i) => {
                const box = card.querySelector('.candidate-bar').getBoundingClientRect();
                return {candidate: i + 1, status: card.dataset.status,
                        phase: phaseOf[card.dataset.status], centre: (box.left + box.right) / 2};
            });
            return {labels, bars};
        }""")
        labels, bars = layout['labels'], layout['bars']
        if chosen is not None:
            assert bars[chosen - 1]['status'] == 'selected', name

        # Every bar's centre is under the label of its own phase, and no
        # label is drawn for a phase with no candidates in it.
        misplaced = [
            (bar['candidate'], bar['phase']) for bar in bars
            if bar['phase'] not in labels
            or not labels[bar['phase']]['left'] <= bar['centre'] <= labels[bar['phase']]['right']
        ]
        assert misplaced == [], f'{name} at {width}px: bars outside their phase label {misplaced}'
        assert set(labels) == {bar['phase'] for bar in bars}, f'{name} at {width}px'
    assert errors == []


# Holds back the batches of a large run until release_batches(), so a test can
# act while the run is going whatever the machine's speed. The tracked timer
# still fires, so wait_for_timers() only means "nothing held" after a release.
HOLD_BATCHES = """() => {
    const tracked = window.setTimeout;
    window.__held = [];
    window.__holding = true;
    window.setTimeout = (fn, delay, ...args) => tracked(() => {
        if (window.__holding) {
            window.__held.push(() => fn(...args));
        } else {
            fn(...args);
        }
    }, delay);
}"""

RELEASE_BATCHES = """() => {
    window.__holding = false;
    window.__held.splice(0).forEach((fn) => fn());
}"""

KEYS = ['Enter', 'Space']


def focused(page):
    """Where keyboard focus is: the id of a widget control, or a description."""
    return page.evaluate("""() => {
        const active = document.activeElement;
        const viz = document.getElementById('secretary-problem-viz');
        if (!active || active === document.body) return 'page body';
        if (!viz.contains(active)) return 'outside the widget';
        if (!active.isConnected) return 'a removed element';
        return active.id || active.className.split(' ')[0];
    }""")


def press_key_on(page, element_id, key):
    page.focus(f'#{element_id}')
    page.keyboard.press(key)


def start_held_large_run(page, key, button='run-100000'):
    page.evaluate(HOLD_BATCHES)
    press_key_on(page, button, key)
    assert page.evaluate('window.secretaryViz.isRunning()'), 'expected a run in progress'


def finish_held_run(page):
    page.evaluate(RELEASE_BATCHES)
    wait_for_timers(page)


@pytest.mark.parametrize('key', KEYS)
def test_keyboard_focus_stays_on_each_button_after_it_redraws(offline_page, app_server, key):
    page, errors = open_simulation(offline_page, app_server)

    for button, expected in [('run-single', 1), ('run-100', 101),
                             ('run-1000', 1101), ('reset', 0)]:
        press_key_on(page, button, key)
        wait_for_timers(page)
        assert results_recorded(page) == expected, button
        assert focused(page) == button, f'focus after {key} on {button}'
    assert errors == []


@pytest.mark.parametrize('key', KEYS)
def test_large_run_keeps_focus_on_reset_then_returns_it(offline_page, app_server, key):
    page, errors = open_simulation(offline_page, app_server)

    start_held_large_run(page, key, 'run-10000')
    assert focused(page) == 'reset'
    assert page.evaluate("document.getElementById('run-10000').disabled")

    finish_held_run(page)
    assert results_recorded(page) == 10_000
    assert count_shown(page) == '10,000'
    assert focused(page) == 'run-10000'
    assert errors == []


@pytest.mark.parametrize('key', KEYS)
def test_reset_during_a_large_run_keeps_focus_on_reset(offline_page, app_server, key):
    page, errors = open_simulation(offline_page, app_server)

    start_held_large_run(page, key)
    page.keyboard.press(key)
    assert results_recorded(page) == 0
    assert focused(page) == 'reset'

    finish_held_run(page)
    assert results_recorded(page) == 0
    assert count_shown(page) == '0'
    assert focused(page) == 'reset'
    assert errors == []


def test_held_enter_does_not_cancel_the_run_it_started(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)
    page.evaluate(HOLD_BATCHES)
    page.focus('#run-100000')

    page.keyboard.down('Enter')
    assert focused(page) == 'reset'
    # A second keydown without a keyup is a key repeat
    page.keyboard.down('Enter')
    page.keyboard.up('Enter')
    assert page.evaluate('window.secretaryViz.isRunning()')

    finish_held_run(page)
    assert results_recorded(page) == 100_000
    assert focused(page) == 'run-100000'
    assert errors == []


def test_focus_is_not_pulled_back_after_tabbing_out(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)

    start_held_large_run(page, 'Enter')
    assert focused(page) == 'reset'
    # The run buttons are off, so Shift+Tab from Reset leaves the widget
    page.keyboard.press('Shift+Tab')
    left_to = page.evaluate('document.activeElement.outerHTML')
    assert focused(page) == 'outside the widget'

    finish_held_run(page)
    assert results_recorded(page) == 100_000
    assert focused(page) == 'outside the widget'
    assert page.evaluate('document.activeElement.outerHTML') == left_to
    assert errors == []


def test_focus_moved_to_the_strip_during_a_run_stays_there(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)

    start_held_large_run(page, 'Enter')
    assert focused(page) == 'reset'
    page.keyboard.press('Tab')
    assert focused(page) == 'candidates-grid'

    finish_held_run(page)
    assert focused(page) == 'candidates-grid'
    assert errors == []


def test_a_run_started_while_the_strip_has_focus_leaves_focus_there(offline_page, app_server):
    page, errors = open_simulation(offline_page, app_server)
    page.evaluate(HOLD_BATCHES)
    page.focus('.candidates-grid')

    # A script click, as from a pointer that does not take focus
    page.evaluate("document.getElementById('run-10000').click()")
    assert page.evaluate('window.secretaryViz.isRunning()')
    assert focused(page) == 'candidates-grid'

    finish_held_run(page)
    assert results_recorded(page) == 10_000
    assert focused(page) == 'candidates-grid'
    assert errors == []


@pytest.mark.parametrize('button, expected', [('run-100', 100), ('run-10000', 10_000)])
def test_holding_enter_on_a_run_button_runs_once(offline_page, app_server, button, expected):
    page, errors = open_simulation(offline_page, app_server)
    page.focus(f'#{button}')

    page.keyboard.down('Enter')
    wait_for_timers(page)
    assert results_recorded(page) == expected
    assert focused(page) == button
    # Key repeats on the button focus came back to must not start another run
    page.keyboard.down('Enter')
    page.keyboard.down('Enter')
    page.keyboard.up('Enter')
    wait_for_timers(page)

    assert results_recorded(page) == expected
    assert errors == []
