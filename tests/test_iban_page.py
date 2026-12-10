"""The one-time IBAN page on 127.0.0.1, tested over real HTTP on a free local port."""

import httpx
import pytest

from harmony_mcp.iban_page import LINK_TTL_SECONDS, IbanLinks
from tests.helpers import TEST_IBAN


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def links(clock):
    links = IbanLinks(now=clock)
    yield links
    links.close()


def test_the_page_shows_a_form_and_listens_on_localhost_only(links):
    url = links.link()
    assert url.startswith("http://127.0.0.1:") and "/iban/" in url
    assert len(url.rsplit("/", 1)[1]) >= 22  # 128-bit random code
    page = httpx.get(url)
    assert page.status_code == 200
    assert '<form method="post"' in page.text and 'name="iban"' in page.text
    assert "TEST only" in page.text
    assert page.headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in page.headers["Content-Security-Policy"]


def test_a_valid_iban_is_saved_once_and_handed_out_once(links):
    url = links.link()
    assert links.take_entered() is None  # nothing entered yet
    saved = httpx.post(url, data={"iban": "nl91 abna 0417 1643 00"})
    assert saved.status_code == 200
    assert "NL91**********4300" in saved.text and TEST_IBAN not in saved.text
    assert links.take_entered() == TEST_IBAN
    assert links.take_entered() is None
    assert httpx.get(url).status_code == 404  # used up
    assert httpx.post(url, data={"iban": TEST_IBAN}).status_code == 404


def test_an_invalid_iban_shows_the_form_again(links):
    url = links.link()
    page = httpx.post(url, data={"iban": "NL00ABNA0417164300"})
    assert page.status_code == 200 and "not a valid IBAN" in page.text
    assert "NL00ABNA0417164300" not in page.text  # never echoed back
    assert links.take_entered() is None
    assert httpx.get(url).status_code == 200  # the link still works


def test_the_same_link_until_it_is_used(links):
    first = links.link()
    assert links.link() == first
    httpx.post(first, data={"iban": TEST_IBAN})
    links.take_entered()
    assert links.link() != first


def test_links_expire_after_15_minutes(links, clock):
    url = links.link()
    clock.now += LINK_TTL_SECONDS + 1
    assert httpx.get(url).status_code == 404
    assert httpx.post(url, data={"iban": TEST_IBAN}).status_code == 404
    assert links.take_entered() is None
    assert links.link() != url


def test_unknown_codes_and_other_paths_are_refused(links):
    url = links.link()
    base = url.split("/iban/")[0]
    assert httpx.get(f"{base}/iban/not-a-real-code").status_code == 404
    assert httpx.get(f"{base}/").status_code == 404
    assert httpx.get(f"{url}?x=1").status_code == 404


def test_a_foreign_host_header_is_refused(links):
    """DNS-rebinding guard: a page on evil.example resolving to 127.0.0.1 is refused."""
    url = links.link()
    assert httpx.get(url, headers={"Host": "evil.example"}).status_code == 404
    response = httpx.post(url, data={"iban": TEST_IBAN}, headers={"Host": "evil.example"})
    assert response.status_code == 404
    assert links.take_entered() is None


def test_oversized_posts_are_refused(links):
    url = links.link()
    response = httpx.post(
        url,
        content=b"iban=" + b"A" * 5000,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert links.take_entered() is None


def test_a_form_posted_from_another_site_is_refused(links):
    """CSRF guard: even with the link, another site cannot submit an IBAN."""
    url = links.link()
    cross_site = httpx.post(url, data={"iban": TEST_IBAN}, headers={"Sec-Fetch-Site": "cross-site"})
    assert cross_site.status_code == 403
    other_origin = httpx.post(
        url, data={"iban": TEST_IBAN}, headers={"Origin": "https://evil.example"}
    )
    assert other_origin.status_code == 403
    assert links.take_entered() is None


def test_a_form_posted_from_the_page_itself_is_accepted(links):
    url = links.link()
    own_origin = url.split("/iban/")[0]
    same = httpx.post(
        url,
        data={"iban": TEST_IBAN},
        headers={"Origin": own_origin, "Sec-Fetch-Site": "same-origin"},
    )
    assert same.status_code == 200
    assert links.take_entered() == TEST_IBAN


def test_origin_null_from_the_page_itself_is_accepted(links):
    """The page sets no-referrer, so a browser may send Origin: null for its own form."""
    url = links.link()
    same = httpx.post(
        url, data={"iban": TEST_IBAN}, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"}
    )
    assert same.status_code == 200
