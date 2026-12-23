import json,time
from pathlib import Path
from dotenv import dotenv_values
from playwright.sync_api import sync_playwright
import argparse
parser=argparse.ArgumentParser(description='Opt-in full library browser acceptance; no model requests')
parser.add_argument('--config',type=Path,required=True);parser.add_argument('--browser',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True);parser.add_argument('--screenshots',type=Path,required=True)
args=parser.parse_args();env=dotenv_values(args.config)
account=json.loads((Path(env['DATA_DIR'])/'server/admin-credentials.json').read_bytes());base=env['PUBLIC_BASE_URL']
args.screenshots.mkdir(parents=True,exist_ok=True);report={'checks':{},'errors':[]};checks=report['checks']
with sync_playwright() as p:
 browser=p.chromium.launch(executable_path=str(args.browser),headless=True,args=['--no-sandbox','--disable-dev-shm-usage','--no-proxy-server'])
 context=browser.new_context(base_url=base,viewport={'width':1500,'height':1000});context.request.post('/api/auth/login',data=account).dispose();page=context.new_page();page.set_default_timeout(45000);page.on('pageerror',lambda e:report['errors'].append(str(e)))
 page.goto('/kb',wait_until='networkidle');page.get_by_role('heading',name='全量知识库',exact=True).wait_for();page.locator('.fl-card').first.wait_for();page.wait_for_function("document.querySelectorAll('.fl-card').length===20")
 assert '46,174' in page.locator('.fl-header').inner_text();assert '816,767' in page.locator('.fl-header').inner_text();checks['counts']=True
 first=page.locator('.fl-card .fl-title').first.inner_text();page.get_by_role('navigation',name='抽取记录分页').get_by_role('button',name='下一页').click();page.wait_for_timeout(1000);page.wait_for_load_state('networkidle');assert len(page.locator('.fl-card').all())==20;checks['pagination']=True
 page.get_by_label('仅看24篇精选记录').check();page.wait_for_timeout(600);page.wait_for_load_state('networkidle');assert '24 篇' in page.locator('.fl-papers .fl-section-head').inner_text();assert '66 条' in page.locator('.fl-main>.fl-section-head').inner_text();checks['featured']=True
 page.locator('.fl-paper-list button').first.click();page.wait_for_load_state('networkidle');page.locator('.fl-records .fl-card').first.wait_for();page.get_by_role('button',name='查看完整记录',exact=True).first.click();page.locator('.fl-details table').wait_for();checks['detail']=True
 page.get_by_role('button',name='加入证据夹',exact=True).first.click();page.get_by_text('已加入证据夹。',exact=True).wait_for();checks['evidence']=True
 page.get_by_role('button',name='阅读原文',exact=True).click();page.locator('.fl-source pre').wait_for();assert len(page.locator('.fl-source pre').inner_text())<=6000;checks['source']=True
 page.get_by_role('button',name='就这篇提问',exact=True).click();page.locator('textarea').first.wait_for();assert page.locator('textarea').first.input_value().startswith('请阅读论文');pin=page.evaluate('history.state.usr.knowledge_release_id');assert pin.startswith('kbr_');checks['ask_draft_no_auto_send']=True
 posts=[]
 def no_model(route):
  posts.append(route.request.post_data_json);route.fulfill(status=400,content_type='application/json',body='{"detail":"isolated browser acceptance: answer not started"}')
 context.route('**/api/conversations/*/messages',no_model);page.reload(wait_until='networkidle');page.locator('textarea').first.fill('请读取这篇论文的一项原始报告值。');page.get_by_role('button',name='发送',exact=True).click()
 for _ in range(100):
  if posts:break
  page.wait_for_timeout(100)
 assert posts and posts[-1].get('knowledge_release_id')==pin;checks['draft_pin_after_reload_and_edit']=True
 context.unroute('**/api/conversations/*/messages',no_model)
 page.goto('/kb',wait_until='networkidle');page.locator('.fl-card').first.wait_for();page.get_by_label('检索范围').select_option('source');page.locator('.fl-search input[type="text"], .fl-search input:not([type])').first.fill('fumaric acid');page.get_by_role('button',name='检索',exact=True).click();page.locator('.fl-source-results article').first.wait_for();assert page.locator('.fl-card').count()==0;checks['source_search']=True
 page.locator('.fl-search input:not([type])').first.fill('zz_test_absent_marker_7bd19');page.get_by_role('button',name='检索',exact=True).click();page.get_by_text('当前条件没有命中。',exact=False).wait_for();checks['no_match']=True
 page.get_by_role('button',name='清空',exact=True).click();page.locator('.fl-card').first.wait_for();page.screenshot(path=str(args.screenshots/'full-desktop.png'),full_page=True)
 page.set_viewport_size({'width':390,'height':844});page.wait_for_timeout(300);assert page.evaluate('document.documentElement.scrollWidth')==390;page.screenshot(path=str(args.screenshots/'full-mobile.png'),full_page=True);checks['mobile_no_overflow']=True
 checks['version_header']=page.evaluate("window.__libraryRelease.startsWith('kbr_')")
 assert not report['errors'];report['passed']=True;context.close();browser.close()
args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False))
