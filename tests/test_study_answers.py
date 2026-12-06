from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from html.parser import HTMLParser
from itertools import combinations, product
from math import prod

import pytest


@dataclass
class Answer:
    key: str = ''
    choices: dict[str, str] = field(default_factory=dict)

    @property
    def value(self):
        return ' '.join(self.choices[self.key].split()) if self.choices else self.key


@dataclass
class Exercise:
    explanation: str
    answers: list[Answer] = field(default_factory=list)
    text: str = ''

    @property
    def values(self):
        return [answer.value for answer in self.answers]


class ExerciseParser(HTMLParser):
    """Read keyed controls and their rendered choices without running the grader."""

    def __init__(self):
        super().__init__()
        self.exercises = []
        self.exercise = None
        self.radios = {}
        self.select = None
        self.choice = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and 'exercise' in attrs.get('class', '').split():
            self.exercise = Exercise(attrs['data-explanation'])
            self.exercises.append(self.exercise)
            self.radios = {}
        if self.exercise is None:
            return
        if tag == 'select':
            self.select = Answer(attrs['data-answer'])
            self.exercise.answers.append(self.select)
        elif tag == 'option':
            self.choice = self.select, attrs['value']
        elif tag == 'input' and attrs.get('type') == 'radio':
            name = attrs['name']
            if name not in self.radios:
                self.radios[name] = Answer()
                self.exercise.answers.append(self.radios[name])
            answer = self.radios[name]
            if 'data-answer' in attrs:
                answer.key = attrs['data-answer']
            self.choice = answer, attrs['value']
        elif tag == 'input' and 'data-answer' in attrs:
            self.exercise.answers.append(Answer(attrs['data-answer']))

    def handle_endtag(self, tag):
        if tag in {'label', 'option'}:
            self.choice = None
        if tag == 'form':
            self.exercise = None

    def handle_data(self, data):
        if self.exercise is not None:
            self.exercise.text += data
        if self.choice is not None:
            answer, value = self.choice
            answer.choices[value] = answer.choices.get(value, '') + data


@pytest.fixture
def exercises(client):
    def read(slug):
        response = client.get(f'/study/{slug}')
        assert response.status_code == 200
        parser = ExerciseParser()
        parser.feed(response.get_data(as_text=True))
        return parser.exercises

    return read


def test_constraint_satisfaction_answers(exercises):
    domain_check, heuristics, cutset = exercises('constraint-satisfaction')
    domains = {variable: {1, 2, 3} for variable in 'ABC'}
    constraints = [('A', 'B'), ('B', 'C')]
    neighbors = {variable: set() for variable in domains}
    for left, right in constraints:
        neighbors[left].add(right)
        neighbors[right].add(left)

    queue = deque((x, y) for x in domains for y in sorted(neighbors[x]))
    while queue:
        x, y = queue.popleft()
        supported = {a for a in domains[x] if any(
            (a < b if (x, y) in constraints else a > b) for b in domains[y]
        )}
        if supported != domains[x]:
            domains[x] = supported
            queue.extend((z, x) for z in neighbors[x] - {y})
    final_domains = ', '.join(
        f'{x}={{{",".join(map(str, sorted(values)))}}}' for x, values in domains.items()
    )
    assert domain_check.values == [final_domains]
    assert final_domains in domain_check.explanation

    # MRV minimizes remaining domain size. LCV minimizes the loss of neighbor support.
    assert heuristics.values == [
        'the variable with the fewest legal values',
        'the value that rules out the fewest neighbor values',
    ]
    # Remove one vertex from each of the fixed number of cycles. Each of the
    # resulting polynomially many cutset assignments leaves a forest.
    assert cutset.values == ['True']


def test_bayesian_network_answers(exercises):
    parameters, separation, query = exercises('bayesian-networks')
    parents = {'A': '', 'B': 'A', 'C': 'A', 'D': 'BC', 'E': 'BC', 'F': 'DE'}
    sizes = dict(zip(parents, (3, 2, 2, 2, 2, 3)))
    counts = {node: (sizes[node] - 1) * prod(sizes[p] for p in incoming)
              for node, incoming in parents.items()}
    assert parameters.values == [str(sum(counts.values()))]
    for node, count in counts.items():
        assert f'{node}:{count}' in parameters.explanation

    def separated(source, targets, given):
        # D-separation reduces to connectivity in the moralized ancestral graph.
        ancestors = set(source + targets + given)
        pending = list(ancestors)
        while pending:
            node = pending.pop()
            missing = set(parents[node]) - ancestors
            pending.extend(missing)
            ancestors.update(missing)
        edges = set()
        for node in ancestors:
            edges.update(combinations(node + parents[node], 2))
        visited = set(given + source)
        frontier = [source]
        while frontier:
            node = frontier.pop()
            connected = {b if a == node else a for a, b in edges if node in (a, b)}
            frontier.extend(connected - visited)
            visited.update(connected)
        return visited.isdisjoint(targets)

    assert separation.values == [str(separated(*claim)) for claim in [
        ('A', 'F', 'BC'), ('F', 'BC', 'A'), ('B', 'C', 'AF'),
    ]]
    # Summing over F cancels its normalized factor, which contains no other
    # unobserved nodes. B and C still occur in several factors and stay in the sum.
    factors = ''.join(
        f'P({node}|{",".join(incoming)})' for node, incoming in parents.items()
        if node not in {'A', 'F'}
    )
    assert query.values == [f'NormalizeA[P(A) ΣB,C {factors}]']


# Table indexed by informed type, then (informed action, uninformed action).
PAYOFFS = {
    'social': {(0, 0): (2, 3), (0, 1): (0, 0), (1, 0): (1, 1), (1, 1): (3, 2)},
    'solitary': {(0, 0): (0, 3), (0, 1): (2, 0), (1, 0): (3, 1), (1, 1): (1, 2)},
}
ACTIONS = range(2)
INFORMED_STRATEGIES = tuple(product(ACTIONS, repeat=2))


def game_payoffs(uninformed, informed, social_prior):
    social, solitary = (table[action, uninformed]
                        for table, action in zip(PAYOFFS.values(), informed))
    return (social_prior * social[1] + (1 - social_prior) * solitary[1],
            social[0], solitary[0])


def pure_equilibria(prior):
    equilibria = set()
    for uninformed, informed in product(ACTIONS, INFORMED_STRATEGIES):
        payoff, *informed_payoffs = game_payoffs(uninformed, informed, prior)
        _, *alternative = game_payoffs(uninformed, tuple(1 - a for a in informed), prior)
        if (payoff >= game_payoffs(1 - uninformed, informed, prior)[0]
                and all(value >= other for value, other in zip(informed_payoffs, alternative))):
            equilibria.add((informed, uninformed))
    return equilibria


def test_bayes_nash_answers(exercises):
    matrix, equilibria, shift = exercises('bayes-nash-equilibrium')
    even_prior, shifted_prior = Fraction(1, 2), Fraction(5, 6)
    cells = [game_payoffs(u, i, even_prior) for u, i in product(ACTIONS, INFORMED_STRATEGIES)]
    assert matrix.values == [f'{u},({social},{solitary})' for u, social, solitary in cells]

    original = pure_equilibria(even_prior)
    assert original == {((0, 1), 0)}
    assert equilibria.values == ['((R,B), Red)']
    changed = pure_equilibria(shifted_prior)
    assert changed - original == {((1, 0), 1)}
    assert original <= changed
    assert shift.values == ['The original remains and ((B,R), Blue) is added']
    for informed in [(0, 1), (1, 0)]:
        for u in ACTIONS:
            payoff = game_payoffs(u, informed, shifted_prior)[0]
            assert str(payoff) in shift.explanation

    # A mixed equilibrium at the even prior: U plays Red with probability
    # 1/4, social plays Blue and solitary splits equally. Solitary and U
    # are indifferent, and social strictly prefers Blue.
    u_red = Fraction(1, 4)
    social_red, solitary_red = [
        u_red * table[0, 0][0] + (1 - u_red) * table[0, 1][0] for table in PAYOFFS.values()
    ]
    social_blue, solitary_blue = [
        u_red * table[1, 0][0] + (1 - u_red) * table[1, 1][0] for table in PAYOFFS.values()
    ]
    assert social_blue > social_red
    assert solitary_blue == solitary_red
    assert sum(game_payoffs(0, (1, i), even_prior)[0] for i in ACTIONS) == sum(
        game_payoffs(1, (1, i), even_prior)[0] for i in ACTIONS
    )
    assert 'pure-strategy' in equilibria.text.lower()
    assert 'pure-strategy' in equilibria.explanation.lower()
    assert 'pure-strategy' in shift.text.lower()
    assert 'pure-strategy' in shift.explanation.lower()


@pytest.mark.parametrize(('index', 'premise', 'consequents', 'conjunction'), [
    (0, 'G(x)', ('D(x)', 'C(x)'), False),
    (1, 'D(x)', ('G(F(x))', 'G(M(x))'), True),
    (2, 'C(x)', ('G(F(x))', 'G(M(x))'), False),
])
def test_logic_translations(exercises, index, premise, consequents, conjunction):
    *translations, _ = exercises('first-order-logic')
    operator = '∧' if conjunction else '∨'
    if index < 2:
        fol = f'∀x{premise}⇒({operator.join(consequents)})'
        assert ''.join(translations[index].values[0].split()) == fol

    # Evaluate each rendered CNF clause for every possible assignment of the
    # predicates at x. Universal closure then gives the same result in any model.
    cnf = ''.join(translations[index].values[-1].split())
    for facts in product((False, True), repeat=3):
        values = dict(zip((premise, *consequents), facts))
        goal = all(facts[1:]) if conjunction else any(facts[1:])
        clause_values = [
            any(values[literal[1:]] is False if literal.startswith('¬') else values[literal]
                for literal in clause.split('∨'))
            for clause in cnf.split(';')
        ]
        assert all(clause_values) == (not facts[0] or goal)


def test_logic_resolution(exercises):
    *_, proof = exercises('first-order-logic')

    def resolve(positive, negative, literal):
        assert literal in positive and f'¬{literal}' in negative
        return (positive - {literal}) | (negative - {f'¬{literal}'})

    father_gene = resolve({'D(a)'}, {'¬D(a)', 'G(F(a))'}, 'D(a)')
    split = resolve(father_gene, {'¬G(F(a))', 'C(F(a))', 'D(F(a))'}, 'G(F(a))')
    maternal_gene = 'G(M(F(a)))'
    paternal_gene = 'G(F(F(a)))'
    no_maternal_gene = {f'¬{maternal_gene}'}
    mother_or_carrier = resolve(split, {'¬D(F(a))', maternal_gene}, 'D(F(a))')
    carrier = resolve(mother_or_carrier, no_maternal_gene, maternal_gene)
    grandparents = resolve(carrier, {'¬C(F(a))', paternal_gene, maternal_gene}, 'C(F(a))')
    assert not resolve(resolve(grandparents, no_maternal_gene, maternal_gene),
                       {f'¬{paternal_gene}'}, paternal_gene)
    stages = [father_gene, split, carrier, grandparents]
    assert [set(answer.replace(' ', '').split('∨')) for answer in proof.values] == stages
    assert f'Reuse ¬{maternal_gene}' in proof.explanation
