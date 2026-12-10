"""Rendering of blog post pages, with and without a hero image."""
from html.parser import HTMLParser


class _BlogCardParser(HTMLParser):
    """Collect links, headings, images, and Read More cues inside <article> cards."""

    def __init__(self):
        super().__init__()
        self.cards = []
        self._card = None
        self._in_h2 = False
        self._current_link = None
        self._current_span = None

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == 'article':
            self._card = {'links': [], 'images': [], 'spans': []}
        elif self._card is not None:
            if tag == 'h2':
                self._in_h2 = True
            elif tag == 'a':
                self._current_link = {
                    'href': attr_map.get('href', ''),
                    'in_h2': self._in_h2,
                    'tabindex': attr_map.get('tabindex'),
                    'aria_hidden': attr_map.get('aria-hidden'),
                    'aria_label': attr_map.get('aria-label'),
                    'has_img': False,
                    'text': [],
                }
            elif tag == 'img':
                self._card['images'].append(attr_map)
                if self._current_link is not None:
                    self._current_link['has_img'] = True
            elif tag == 'span':
                self._current_span = {'attrs': attr_map, 'text': []}

    def handle_endtag(self, tag):
        if self._card is None:
            return
        if tag == 'article':
            self.cards.append(self._card)
            self._card = None
        elif tag == 'h2':
            self._in_h2 = False
        elif tag == 'a' and self._current_link is not None:
            self._current_link['text'] = ''.join(self._current_link['text']).strip()
            self._card['links'].append(self._current_link)
            self._current_link = None
        elif tag == 'span' and self._current_span is not None:
            self._current_span['text'] = ''.join(self._current_span['text']).strip()
            self._card['spans'].append(self._current_span)
            self._current_span = None

    def handle_data(self, data):
        if self._current_link is not None:
            self._current_link['text'].append(data)
        if self._current_span is not None:
            self._current_span['text'].append(data)


def _parse_cards(html):
    parser = _BlogCardParser()
    parser.feed(html)
    return parser.cards


def test_post_with_hero_image_renders_img(client, make_post):
    make_post('with-image', title='Post With Image',
              image_url='/static/images/profile.jpg')

    html = client.get('/blog/with-image').get_data(as_text=True)

    assert 'src="/static/images/profile.jpg"' in html
    assert 'Post With Image' in html


def test_post_without_hero_image_has_no_hero_img(client, make_post):
    make_post('no-image', title='Post Without Image', body='Plain text body.')

    html = client.get('/blog/no-image').get_data(as_text=True)

    assert 'Post Without Image' in html
    # The hero <img> block is the only w-full h-auto image in blog_post.html.
    assert 'class="w-full h-auto"' not in html


def test_interview_post_shows_disclosure_and_audio_instead_of_hero(client, make_post):
    make_post('an-interview', title='An Interview',
              image_url='/static/images/profile.jpg',
              body='### A question?\n\nAn answer.',
              extra_front_matter=('format: "interview"',
                                  'audio_url: "/static/audio/an-interview.m4a"',
                                  'audio_length: "12 min"'))

    html = client.get('/blog/an-interview').get_data(as_text=True)

    assert 'asked live by an AI interviewer' in html
    assert '<audio' in html and 'src="/static/audio/an-interview.m4a"' in html
    assert 'blog-content interview-content' in html
    assert 'class="w-full h-auto"' not in html


def test_post_body_markdown_is_rendered(client, make_post):
    make_post('rich-post', title='Rich Post',
              body='Some **bold** text.\n\n```python\nprint("hi")\n```')

    html = client.get('/blog/rich-post').get_data(as_text=True)

    assert '<strong>bold</strong>' in html
    assert 'codehilite' in html


def test_post_metadata_shown_in_header(client, make_post):
    make_post('meta-post', title='Meta Post', date='2024-05-01')

    html = client.get('/blog/meta-post').get_data(as_text=True)

    assert 'May 01, 2024' in html
    assert 'Testing' in html          # category badge
    assert '3 min read' in html       # read_time
    assert 'An excerpt' in html


def test_prev_next_navigation_links(client, make_post):
    make_post('older-post', title='Older Post', date='2024-01-01')
    make_post('newer-post', title='Newer Post', date='2024-02-01')

    html = client.get('/blog/newer-post').get_data(as_text=True)

    assert '/blog/older-post' in html


def test_blog_index_lists_posts(client, make_post):
    make_post('listed-post', title='Listed Post')

    html = client.get('/blog').get_data(as_text=True)

    assert 'Listed Post' in html
    assert '/blog/listed-post' in html


def test_series_hub_and_ordered_post_navigation(client, make_post, monkeypatch):
    first = make_post('series-first', title='Trust First', date='2026-07-30')
    second = make_post('series-second', title='Measure Value', date='2026-07-31')
    monkeypatch.setattr(
        'app.BLOG_SERIES',
        {'test-series': {
            'title': 'Test Series',
            'eyebrow': 'Two parts',
            'description': 'A series description.',
            'post_slugs': [first.stem, second.stem],
        }},
    )

    hub = client.get('/blog/series/test-series')
    assert hub.status_code == 200
    html = hub.get_data(as_text=True)
    assert html.index('Trust First') < html.index('Measure Value')
    assert '/blog/series/test-series' in client.get('/blog/series-first').get_data(as_text=True)
    assert '/blog/series-second' in client.get('/blog/series-first').get_data(as_text=True)


def test_unknown_blog_series_returns_404(client):
    assert client.get('/blog/series/not-a-series').status_code == 404


def test_blog_cards_have_single_article_link_and_optional_category_link(client, make_post):
    make_post('with-image', title='With Image', date='2024-05-03',
              image_url='/static/images/profile.jpg', category='Testing')
    make_post('without-image', title='Without Image', date='2024-05-02',
              image_url=None, category='Testing')
    make_post('without-category', title='Without Category', date='2024-05-01',
              image_url=None, category=None)

    index_cards = _parse_cards(client.get('/blog').get_data(as_text=True))
    assert len(index_cards) == 3

    expected = [
        ('with-image', 'With Image', 'Testing', True),
        ('without-image', 'Without Image', 'Testing', False),
        ('without-category', 'Without Category', None, False),
    ]
    for card, (slug, title, category, has_image) in zip(index_cards, expected):
        exposed_links = [
            link for link in card['links']
            if link['aria_hidden'] != 'true' and link['tabindex'] != '-1'
        ]
        hidden_links = [
            link for link in card['links']
            if link['aria_hidden'] == 'true' and link['tabindex'] == '-1'
        ]
        assert len(exposed_links) + len(hidden_links) == len(card['links'])

        article_links = [link for link in exposed_links if link['href'] == f'/blog/{slug}']
        assert len(article_links) == 1
        assert article_links[0]['in_h2'] is True
        assert article_links[0]['text'] == title

        if category is None:
            assert len(exposed_links) == 1
        else:
            assert len(exposed_links) == 2
            cat_links = [link for link in exposed_links if link['href'] == '/blog/category/testing']
            assert len(cat_links) == 1
            assert cat_links[0]['text'] == category

        if has_image:
            assert len(card['images']) == 1
            assert card['images'][0].get('alt') == ''
            assert len(hidden_links) == 1
            assert hidden_links[0]['href'] == f'/blog/{slug}'
            assert hidden_links[0]['aria_label'] == title
            assert hidden_links[0]['has_img'] is True
        else:
            assert card['images'] == []
            assert hidden_links == []

        assert not any('Read More' in link['text'] for link in card['links'])
        read_more_spans = [span for span in card['spans'] if 'Read More →' in span['text']]
        assert len(read_more_spans) == 1
        assert read_more_spans[0]['attrs'].get('aria-hidden') == 'true'

    category_cards = _parse_cards(client.get('/blog/category/testing').get_data(as_text=True))
    assert len(category_cards) == 2
    for card in category_cards:
        exposed_links = [
            link for link in card['links']
            if link['aria_hidden'] != 'true' and link['tabindex'] != '-1'
        ]
        assert len(exposed_links) == 2
        assert sum(1 for link in exposed_links if link['in_h2']) == 1
        assert not any('Read More' in link['text'] for link in card['links'])
