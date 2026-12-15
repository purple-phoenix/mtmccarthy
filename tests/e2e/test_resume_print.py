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


def faintest_letters(document, text):
    """For each place the text appears, the darkest pixel of its faintest letter."""
    found = []
    for sheet in document:
        text_page = sheet.get_textpage()
        image = sheet.render(scale=RENDER_SCALE).to_pil().convert('L')
        height = sheet.get_height()
        search = text_page.search(text, match_case=True, match_whole_word=True)
        while match := search.get_next():
            letters = []
            for index in range(match[0], match[0] + match[1]):
                if text_page.get_text_range(index, 1).isspace():
                    continue
                left, bottom, right, top = text_page.get_charbox(index)
                letters.append(image.crop([round(edge * RENDER_SCALE) for edge in (
                    left, height - top, right, height - bottom)]).getextrema()[0])
            found.append(max(letters))
    return found


def test_name_and_section_headings_print_dark_without_backgrounds(printed_resume):
    faintest = {text: faintest_letters(printed_resume, text) for text in HEADINGS}
    assert all(faintest.values()), f'missing from the printed resume: {faintest}'
    assert all(level <= DARK for levels in faintest.values() for level in levels), faintest


def test_skip_link_is_not_printed(printed_resume):
    pages = [sheet.get_textpage().get_text_range() for sheet in printed_resume]
    assert 'Professional Summary' in ''.join(pages)
    assert not [n for n, text in enumerate(pages, 1) if 'Skip to main content' in text]
