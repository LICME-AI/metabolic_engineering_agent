"""Bounded public DOI metadata; no private record content leaves the host."""
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
import logging
import traceback
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)


def plain(value):
    class Text(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_data(self, data):
            self.parts.append(data)
    parser = Text()
    parser.feed(value)
    return ' '.join(unescape(''.join(parser.parts)).split())


def retrieve(paper):
    doi = paper.removeprefix('DOI:')
    for proxy in [False, True]:
        try:
            with httpx.Client(trust_env=proxy, timeout=12, follow_redirects=False) as client:
                response = client.get('https://api.crossref.org/works/' + quote(doi, safe=''))
                response.raise_for_status()
                if len(response.content) > 1048576:
                    raise ValueError('DOI metadata exceeds budget')
                data = response.json()['message']
            if data['DOI'].casefold() != doi.casefold() or not data.get('title'):
                raise ValueError('DOI metadata identity differs')
            return paper, {'title': plain(data['title'][0]), 'doi': data['DOI'],
                           'source': 'https://api.crossref.org/works/' + quote(doi, safe=''),
                           'type': data.get('type'), 'published': data.get('published'),
                           'journal': data.get('container-title')}
        except Exception as exc:
            log.error('Public DOI metadata unavailable (proxy=%s):\n%s', proxy, traceback.format_exc())
            if isinstance(exc, httpx.HTTPStatusError):
                break
    return paper, {'status': 'unavailable_use_frozen_source_title'}


def collect(papers):
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(retrieve, papers))
