"""Provider-neutral API URLs with exactly one API version suffix."""
from urllib.parse import urlsplit, urlunsplit


def api_endpoint(base_url: str, resource: str) -> str:
    if resource not in {'messages', 'chat/completions', 'models'}:
        raise ValueError('Unsupported model API resource')
    parsed = urlsplit(base_url.strip())
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('模型服务地址必须是无凭据、查询参数和片段的 HTTP(S) Base URL')
    path = parsed.path.rstrip('/')
    if not path.endswith('/v1'):
        path += '/v1'
    return urlunsplit((parsed.scheme, parsed.netloc, path + '/' + resource, '', ''))
