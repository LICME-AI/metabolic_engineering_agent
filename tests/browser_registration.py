"""Exercise public self-registration through the real browser and reverse proxy."""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import time
import traceback
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import sync_playwright


def fetch_json(page, path, method='GET'):
    result = page.evaluate('''async ({path, method}) => {
        const response = await fetch(path, {method, credentials: 'same-origin'});
        return {status: response.status, body: await response.json()};
    }''', {'path': path, 'method': method})
    assert result['status'] < 400, f"{method} {path} returned {result['status']}"
    return result['body']


def exercise(args, report):
    account = json.loads(args.account.read_text())
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(args.browser), headless=True,
            args=['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'])
        try:
            page = browser.new_page(viewport={'width': 1365, 'height': 900})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_default_timeout(12000)
            page.goto(args.base, wait_until='networkidle', timeout=20000)
            page.get_by_role('tab', name='注册', exact=True).click()
            page.get_by_placeholder('字母、数字,2 位以上').fill(account['username'])
            page.get_by_placeholder('界面上显示的名字,可以写中文').fill(account['display_name'])
            page.get_by_placeholder('至少 6 位', exact=True).fill(account['password'])
            page.get_by_placeholder('和上面一样', exact=True).fill(account['password'])
            with page.expect_response(lambda response: response.request.method == 'POST' and
                                      response.url.endswith('/api/auth/register')) as pending:
                page.get_by_role('button', name='注册并进入', exact=True).click()
            response = pending.value
            report['registration_status'] = response.status
            if not response.ok:
                report['registration_detail'] = response.json().get('detail')
            assert response.ok, 'Public registration was rejected: ' + str(report.get('registration_detail'))
            user = response.json()['user']
            assert not user['is_admin'], 'Self-registration unexpectedly created an administrator'
            report['new_account'] = {k: user[k] for k in ['id', 'username', 'is_admin', 'daily_token_limit', 'effective_limit']}
            account['id'] = user['id']
            args.account.write_text(json.dumps(account, ensure_ascii=False, indent=2) + '\n')
            args.account.chmod(0o600)
            page.locator('textarea').first.wait_for(state='visible')
            me = fetch_json(page, '/api/auth/me')
            assert me['id'] == user['id'] and me['daily_token_limit'] == args.expected_initial_quota
            report['automatic_login'] = 'passed'
            counts = fetch_json(page, '/api/kb/overview')['counts']
            if args.expected_papers is not None:
                assert counts['papers'] == args.expected_papers
            if args.expected_records is not None:
                assert counts['records'] == args.expected_records
            report['knowledge_counts'] = counts
            admin_status = page.evaluate('async () => (await fetch("/api/admin/users")).status')
            assert admin_status == 403
            report['administrator_access'] = 'rejected'
            fetch_json(page, '/api/auth/logout', 'POST')
            page.reload(wait_until='networkidle')
            page.get_by_placeholder('输入账号').fill(account['username'])
            page.get_by_placeholder('输入密码').fill(account['password'])
            page.get_by_role('button', name='登录', exact=True).click()
            page.locator('textarea').first.wait_for(state='visible')
            assert fetch_json(page, '/api/auth/me')['id'] == user['id']
            report['logout_and_fresh_login'] = 'passed'
            assert not errors, str(errors)
            report['page_errors'] = errors
            page.screenshot(path=str(args.output.with_suffix('.png')), full_page=False)
        finally:
            browser.close()
    with httpx.Client(base_url=args.base, trust_env=False, timeout=15) as client:
        for path in ['/api/conversations', '/api/kb/overview', '/api/admin/users']:
            assert client.get(path).status_code == 401
        if not args.direct_backend:
            for path in ['/mcp', '/gw/v1/messages', '/.env']:
                assert client.get(path).status_code == 404
        docs = client.get('/api/docs'); assert docs.status_code == 200
        schema = client.get('/api/openapi.json'); schema.raise_for_status()
        assert '/api/auth/register' in schema.json()['paths']
        assert client.post('/api/auth/register', json={}).status_code == 422
        health = client.get('/api/health'); health.raise_for_status()
        assert health.json()['ok']
        report['proxy_and_access_checks'] = 'passed' if not args.direct_backend else 'direct backend passed; proxy-only guards skipped'
        report['public_proxy_checked'] = not args.direct_backend
        report['backend_healthy'] = True
        report['model_mock'] = bool(health.json()['mock'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--account', type=Path, required=True)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-initial-quota', type=int, default=0)
    parser.add_argument('--expected-papers', type=int)
    parser.add_argument('--expected-records', type=int)
    parser.add_argument('--direct-backend', action='store_true', help='Only for an isolated loopback backend; skips proxy-only guards')
    args = parser.parse_args()
    if args.direct_backend:
        hostname = urlsplit(args.base).hostname
        if hostname != 'localhost':
            try:
                loopback = ipaddress.ip_address(hostname or '').is_loopback
            except ValueError:
                loopback = False
            if not loopback:
                parser.error('--direct-backend requires an explicit loopback URL')
    started = time.monotonic()
    report = {'passed': False, 'new_model_calls': 0}
    try:
        exercise(args, report)
        report['passed'] = True
    except Exception:
        error = traceback.format_exc().replace(json.loads(args.account.read_text())['password'], '[redacted]')
        error = re.sub(r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', '[redacted token]', error)
        report['error'] = error
    report['seconds'] = round(time.monotonic() - started, 2)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
