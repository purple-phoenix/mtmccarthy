"""The resume's "Download PDF" button opens the browser's print dialog, where
background graphics are off by default. These tests read the resulting PDF."""
import pypdfium2 as pdfium
import pytest

pytestmark = pytest.mark.e2e

HEADINGS = ['Matt McCarthy', 'Professional Summary', 'Technical Skills',
            'Work Experience', 'Side Projects', 'Education']
RENDER_SCALE = 2
DARK = 100  # highest grey level, out of 255, that counts as dark text


@pytest.fixture(params=['Letter', 'A4'])
def printed_resume(request, page, app_server):
    page.route('**/*', lambda route: route.continue_()
               if route.request.url.startswith(app_server) else route.abort())
    assert page.goto(f'{app_server}/resume').ok
    document = pdfium.PdfDocument(page.pdf(format=request.param, print_background=False))
    yield document
    document.close()


def darkest_pixels(document, text):
    """The darkest grey level inside each place the text appears."""
    found = []
    for sheet in document:
        text_page = sheet.get_textpage()
        image = sheet.render(scale=RENDER_SCALE).to_pil().convert('L')
        search = text_page.search(text, match_case=True, match_whole_word=True)
        while match := search.get_next():
            boxes = [text_page.get_charbox(i) for i in range(match[0], match[0] + match[1])]
            left, right = min(b[0] for b in boxes), max(b[2] for b in boxes)
            bottom, top = min(b[1] for b in boxes), max(b[3] for b in boxes)
            height = sheet.get_height()
            found.append(image.crop([round(edge * RENDER_SCALE) for edge in (
                left, height - top, right, height - bottom)]).getextrema()[0])
    return found


def test_name_and_section_headings_print_dark_without_backgrounds(printed_resume):
    darkest = {text: darkest_pixels(printed_resume, text) for text in HEADINGS}
    assert all(darkest.values()), f'missing from the printed resume: {darkest}'
    assert all(level <= DARK for levels in darkest.values() for level in levels), darkest


def test_skip_link_is_not_printed(printed_resume):
    pages = [sheet.get_textpage().get_text_range() for sheet in printed_resume]
    assert 'Professional Summary' in ''.join(pages)
    assert not [n for n, text in enumerate(pages, 1) if 'Skip to main content' in text]
