"""Verify real HTTP browser submission, UUID compatibility and rendered replies."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time
import traceback

from playwright.sync_api import sync_playwright


def browser_json(page, path, method='GET'):
    result = page.evaluate('''async ({path, method}) => {
        const response = await fetch(path, {method, credentials: 'same-origin'});
        return {status: response.status, data: await response.json()};
    }''', {'path': path, 'method': method})
    assert result['status'] < 400, f"Request failed: {method} {path}: {result['status']}"
    return result['data']


def exercise(args, report):
    account = json.loads(args.account.read_text())
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=str(args.browser), headless=True,
            args=['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server',
                  '--host-resolver-rules=MAP agent-http.test 127.0.0.1'],
        )
        try:
            page = browser.new_page(viewport={'width': 1365, 'height': 900})
            page.set_default_timeout(15000)
            responses, page_errors = [], []
            page.on('pageerror', lambda error: page_errors.append(str(error)))

            def message_response(response):
                if response.request.method == 'POST' and response.url.endswith('/messages'):
                    responses.append(response)

            page.on('response', message_response)
            page.goto(args.url, wait_until='networkidle', timeout=25000)
            report['secure_context'] = page.evaluate('isSecureContext')
            assert not report['secure_context'], 'Regression requires a non-localhost HTTP origin'
            page.get_by_placeholder('输入账号').fill(account['username'])
            page.get_by_placeholder('输入密码').fill(account['password'])
            page.get_by_role('button', name='登录', exact=True).last.click()
            page.locator('textarea').first.wait_for()
            report['browser_login'] = 'passed'
            if not args.knowledge:
                for select in page.locator('select').all():
                    if select.locator('option[value="none"]').count():
                        select.select_option('none')
                        break
            page.locator('textarea').first.fill(args.prompt)
            page.get_by_role('button', name='发送', exact=True).click()
            deadline = time.monotonic() + 8
            uuid_error_seen = False
            while not responses and time.monotonic() < deadline:
                if page.get_by_text('crypto.randomUUID is not a function', exact=True).count():
                    uuid_error_seen = True
                    break
                page.wait_for_timeout(200)
            report['message_posts'] = len(responses)
            report['uuid_error_visible'] = uuid_error_seen or 'crypto.randomUUID is not a function' in page.locator('body').inner_text()
            if not responses:
                report['failure_page_text'] = page.locator('body').inner_text()[-2000:]
                report['page_errors'] = page_errors
            assert responses, 'Browser never submitted the message; crypto.randomUUID error=' + str(report['uuid_error_visible'])
            response = responses[0]
            assert response.ok, f'Message submission returned {response.status}'
            submitted = response.request.post_data_json
            result = response.json()
            report['client_msg_id'] = submitted.get('client_msg_id')
            report['run_id'] = result['run_id']
            report['conversation_id'] = response.url.removesuffix('/messages').rsplit('/', 1)[1]
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                trace = browser_json(page, '/api/runs/' + result['run_id'] + '/trace')
                state = trace['run']['status']
                if state not in {'queued', 'running', 'waiting_user'}:
                    assert state == 'completed', f'Run failed: {state}: {trace["run"].get("error")}'
                    break
                page.wait_for_timeout(500)
            else:
                browser_json(page, '/api/runs/' + result['run_id'] + '/stop', 'POST')
                raise TimeoutError('Browser acceptance exceeded the run deadline')
            detail = browser_json(page, '/api/conversations/' + report['conversation_id'])
            answer = [message for message in detail['messages'] if message['role'] == 'assistant'][-1]
            assert answer['content'], 'Assistant reply is empty'
            page.locator('[data-tip="复制回答"]').last.wait_for(state='visible', timeout=10000)
            report['reply_rendered'] = True
            report['answer_characters'] = len(answer['content'])
            copy_button = page.locator('[data-tip="复制回答"]').last
            copy_button.click()
            page.evaluate('''() => {
                const input = document.createElement('textarea');
                input.id = 'compat-clipboard-acceptance';
                document.body.append(input);
            }''')
            paste_target = page.locator('#compat-clipboard-acceptance')
            paste_target.focus()
            page.keyboard.press('Control+V')
            page.wait_for_timeout(150)
            assert paste_target.input_value() == answer['content'], 'Clipboard paste differs from the assistant answer'
            paste_target.evaluate('(element) => element.remove()')
            report['clipboard_roundtrip'] = 'passed'
            page.wait_for_timeout(3500)
            page.evaluate('''() => {
                window.savedExecCommand = document.execCommand;
                document.execCommand = () => false;
            }''')
            copy_button.click()
            dialog = page.get_by_role('dialog', name='手动复制文本')
            dialog.wait_for(state='visible')
            assert dialog.get_by_role('textbox', name='待复制文本').input_value() == answer['content']
            assert not page.get_by_text('已复制', exact=True).count(), 'Failed copy falsely reported success'
            dialog.get_by_role('button', name='关闭', exact=True).click()
            page.evaluate('() => { document.execCommand = window.savedExecCommand; }')
            report['clipboard_manual_fallback'] = 'passed'
            report['citations'] = len(answer.get('citations', []))
            if args.knowledge:
                assert report['citations'] > 0, 'Knowledge reply has no citations'
            report['run_status'] = state
            report['stats'] = trace['run'].get('stats')
            report['page_errors'] = page_errors
            assert not page_errors, str(page_errors)
            report['uuid_checks'] = page.evaluate('''() => {
                const ids = Array.from({length: 5000}, () => crypto.randomUUID());
                return {count: ids.length, unique: new Set(ids).size,
                    valid: ids.every(id => /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id))};
            }''')
            assert report['uuid_checks'] == {'count': 5000, 'unique': 5000, 'valid': True}
            if args.shim:
                secure_page = browser.new_page()
                html = '<script>window.beforeUUID = crypto.randomUUID;</script><script>' + args.shim.read_text() + '</script>'
                secure_page.route('https://uuid-native.test/', lambda route: route.fulfill(content_type='text/html', body=html))
                secure_page.goto('https://uuid-native.test/')
                report['native_preserved'] = secure_page.evaluate('isSecureContext && crypto.randomUUID === beforeUUID')
                assert report['native_preserved'], 'Compatibility script changed a native implementation'
                secure_page.close()
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--account', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--shim', type=Path)
    parser.add_argument('--knowledge', action='store_true')
    parser.add_argument('--prompt', default='[HTTP UUID 验收] 你好，请简短回答。')
    parser.add_argument('--timeout', type=int, default=90)
    args = parser.parse_args()
    report = {'passed': False}
    started = time.monotonic()
    try:
        exercise(args, report)
        report['passed'] = True
    except Exception:
        error = traceback.format_exc()
        account = json.loads(args.account.read_text())
        error = error.replace(account['password'], '[redacted]')
        report['error'] = re.sub(r'(?im)^.*(?:cookie:|authorization:).*$', '[redacted request credential header]', error)
    report['seconds'] = round(time.monotonic() - started, 2)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
