"""A real page's address with one slash on the end leads to the page."""
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest
from werkzeug.test import EnvironBuilder, run_wsgi_app

import app as site
from conftest import PROJECT_ROOT


def sitemap_paths(client):
    sitemap = ElementTree.fromstring(client.get('/sitemap.xml').data)
    return [urlsplit(loc.text).path for loc in sitemap.iterfind('{*}url/{*}loc')]


def open_raw(path, method='GET'):
    """Hand the app a path exactly as a server would.

    The test client tidies doubled slashes and reads `//evil.example/` as a
    host name, so it cannot send these addresses.
    """
    environ = EnvironBuilder(method=method).get_environ()
    environ['PATH_INFO'] = path
    body, status, headers = run_wsgi_app(site.app, environ)
    return int(status.split()[0]), headers


@pytest.mark.parametrize('method', ['GET', 'HEAD'])
def test_every_page_redirects_once_from_its_slash_address(client, method):
    paths = [path for path in sitemap_paths(client) if path != '/']
    assert '/about' in paths and any(path.startswith('/blog/') for path in paths)
    for path in paths:
        response = client.open(f'{path}/?a=1&b=x%20y%26z', method=method)
        assert response.status_code == 301, path
        assert response.headers['Location'] == f'{path}?a=1&b=x%20y%26z'
        assert client.open(response.headers['Location'], method=method).status_code == 200, path


def test_redirect_without_a_query_has_no_question_mark(client):
    response = client.get('/about/')
    assert response.status_code == 301
    assert response.headers['Location'] == '/about'


@pytest.mark.parametrize('method', ['POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
def test_other_methods_are_not_redirected(client, method):
    assert client.get('/about/').status_code == 301
    assert client.open('/about/', method=method).status_code == 404


@pytest.mark.parametrize('method', ['GET', 'HEAD'])
@pytest.mark.parametrize('path', [
    '/nope/', '/about//', '/sitemap.xml/', '/blog/nope/',
    '//evil.example/', '//evil.example/about/', '/\\evil.example/',
])
def test_wrong_addresses_stay_not_found(path, method):
    assert open_raw('/about/', method)[0] == 301
    status, headers = open_raw(path, method)
    assert status == 404
    assert 'Location' not in headers


def test_unpublished_drafts_stay_not_found(client):
    drafts = [p.stem for p in (PROJECT_ROOT / 'content' / 'drafts').glob('*.md')
              if p.name != 'README.md']
    assert drafts, 'expected drafts in content/drafts'
    published = site.load_blog_posts()[0]['slug']
    assert client.get(f'/blog/{published}/').status_code == 301
    for slug in drafts:
        status, headers = open_raw(f'/blog/{slug}/')
        assert (status, headers.get('Location')) == (404, None), slug
