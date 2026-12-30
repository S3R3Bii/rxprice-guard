"""Optional Chromium QA on loopback with synthetic data and an optional annual file. Run in a separate Playwright environment."""
import argparse
import hashlib
import importlib.metadata
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import shutil
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent
AXE_SHA = '29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c'
NDC = '00000000001'


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def scan(page, label, report):
    findings = page.evaluate("""async () => {
        const data = await axe.run(document);
        return {
            passedRules: data.passes.length,
            incomplete: data.incomplete.map(rule => rule.id),
            violations: data.violations.map(rule => ({
                id:rule.id, impact:rule.impact, targets:rule.nodes.map(n => n.target)
            }))
        };
    }""")
    report['axe'][label] = findings


def tab_to(page, selector):
    # Native dates can have multiple internal Tab stops.
    for _ in range(14):
        page.keyboard.press('Tab')
        if page.locator(selector).evaluate("el => el === document.activeElement"):
            check(page.locator(selector).evaluate(
                "el => el.matches(':focus-visible') && parseFloat(getComputedStyle(el).outlineWidth) >= 3"
            ), 'missing visible focus on ' + selector)
            return
    raise AssertionError('unreachable control: ' + selector)


def layout(page, label, report):
    overflow = page.evaluate("""() => {
      const all = [document.documentElement,...document.querySelectorAll(
          'main,section,article,dl,dd,input,select,button,summary,[role=status]')];
      return all.filter(el => el.offsetWidth && el.scrollWidth > el.clientWidth + 1)
                .map(el => el.id || el.tagName);
    }""")
    report['overflow'][label] = overflow


def exercise(page, origin, output, report, server, expect):
    page.set_default_timeout(6000)
    page.goto(origin + '/')
    page.add_script_tag(path=report.pop('script'))
    report['axe_version'] = page.evaluate('axe.version')
    expect(page.get_by_role('heading', name='RxPrice Guard', exact=True)).to_be_visible()
    for selector, name in [
        ('#ndc', 'National Drug Code (NDC)'), ('#effective', 'Service date'),
        ('#knowledge', 'Knowledge date'), ('#unit', 'Expected pricing unit'),
        ('#check-button', 'Check reference'), ('#compare-date', 'Second service date'),
        ('#compare-button', 'Compare dates')
    ]:
        expect(page.locator(selector)).to_have_accessible_name(name)
    expect(page.get_by_role('status')).to_have_count(2)
    result = page.locator('#result')
    pair = page.locator('#compare-output')
    status = page.locator('#status')
    ndc = page.locator('#ndc')
    submit = page.locator('#check-button')
    scan(page, 'initial', report)
    for selector in ('#ndc', '#effective', '#knowledge', '#unit', '#check-button'):
        tab_to(page, selector)
    page.keyboard.press('Enter')
    expect(result).to_contain_text('Synthetic reference 2.10 per EA')
    expect(status).to_contain_text('Synthetic reference available')
    expect(submit).to_be_focused()
    tab_to(page, '#result summary')
    page.keyboard.press('Space')
    expect(result.locator('dl')).to_be_visible()
    expect(result).to_contain_text(report['inputs']['demo.json'])
    for selector in ('#compare-date', '#compare-button'):
        tab_to(page, selector)
    page.keyboard.press('Enter')
    expect(pair.locator('article')).to_have_count(2)
    expect(pair.locator('article').first).to_contain_text('Synthetic reference 2.10 per EA')
    expect(pair.locator('article').last).to_contain_text('Stale snapshot')
    expect(pair.locator('article').last).not_to_contain_text('2.10 per EA')
    expect(pair).to_have_attribute('aria-busy', 'false')
    for detail in pair.locator('summary').all():
        detail.click()
    report['keyboard'] = 'forms, date controls, focus indication, submit, expand and compare'
    expect(page.get_by_role('status')).to_have_count(2)
    page.evaluate('window.scrollTo(0,0)')
    for width in (1440, 900, 768, 390, 320):
        page.set_viewport_size({'width':width,'height':900})
        label = f'{width}px'
        layout(page, label, report)
        if width in (1440, 320):
            scan(page, label, report)
            page.screenshot(path=output / (label + '.png'), full_page=True)
    page.set_viewport_size({'width':1280,'height':900})
    page.evaluate("document.documentElement.style.fontSize='200%'")
    layout(page, '200% root font', report)
    page.evaluate("document.documentElement.style.fontSize=''")
    page.emulate_media(forced_colors='active')
    ndc.focus()
    page.keyboard.press('Tab')
    check(page.locator('#effective').evaluate("e => e.matches(':focus-visible')"), 'forced colors focus')
    layout(page, 'forced colors', report)
    page.emulate_media(forced_colors='none')

    def lookup(code, text):
        ndc.fill(code)
        expect(result).to_be_empty()
        expect(pair).to_be_empty()
        submit.click()
        expect(status).to_contain_text(text)
        expect(result).not_to_contain_text('Synthetic reference 2.10')

    lookup('00000000002', 'Duplicate rows')
    lookup('00000000003', 'Conflicting records')
    result.locator('summary').click()
    expect(result).to_contain_text('4, 5')
    scan(page, 'conflict', report)
    lookup('00000000004', 'No matching row')
    page.locator('#unit').select_option('GM')
    lookup(NDC, 'Pricing units differ')
    page.locator('#unit').select_option('EA')
    page.locator('#knowledge').fill('2026-01-06')
    lookup(NDC, 'No eligible snapshot')
    page.locator('#knowledge').fill('2026-12-30')
    ndc.fill('123')
    submit.click()
    expect(ndc).to_be_focused()
    check(ndc.evaluate('e => e.validity.patternMismatch'), 'invalid code escaped form validation')
    expect(result).to_be_empty()
    ndc.fill(NDC)

    # Let the actual handler deny the request instead of substituting an error response.
    def viewer(route):
        headers = dict(route.request.headers)
        headers['x-demo-role'] = 'viewer'
        route.continue_(headers=headers)

    page.route('**/lookup', viewer, times=1)
    submit.click()
    expect(status).to_contain_text('Access denied')
    real_db = server.DB
    server.DB = real_db.with_name('missing.sqlite')
    submit.click()
    expect(status).to_contain_text('Service unavailable')
    check(not server.DB.exists(), 'missing database was unexpectedly created')
    scan(page, 'error', report)

    # The partial fixture is synthetic, in its own isolated database.
    server.DB = real_db.with_name('partial.sqlite')
    submit.click()
    expect(status).to_contain_text('Partial evidence')
    expect(result).to_contain_text('Unverified candidate 2.10 per EA')
    expect(result).not_to_contain_text('Synthetic reference 2.10')
    scan(page, 'partial', report)
    server.DB = real_db
    # Hold one successful response until an edit has invalidated its request.
    pending = []
    page.route('**/lookup', lambda route: pending.append(route), times=1)
    with page.expect_request('**/lookup'):
        page.evaluate("() => { window.lateReply = single.run([value('effective')]); }")
    expect(result).to_have_attribute('aria-busy', 'true')
    ndc.fill('00000000002')
    with page.expect_response('**/lookup') as response:
        pending[0].continue_()
    check(response.value.status == 200, 'expected a successful delayed response')
    page.evaluate('() => window.lateReply')
    expect(status).to_contain_text('Inputs changed')
    expect(result).to_be_empty()
    expect(result).to_have_attribute('aria-busy', 'false')
    report['late_response_discarded'] = True


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--chromium', type=Path, required=True)
    args.add_argument('--axe', type=Path, required=True, help='axe-core 4.14.1 axe.min.js from npm')
    args.add_argument('--output', type=Path, required=True, help='new QA folder outside source')
    args.add_argument('--annual-dir', type=Path, help='optional verified full-year evidence folder')
    options = args.parse_args()
    check(hashlib.sha256(options.axe.read_bytes()).hexdigest() == AXE_SHA, 'wrong axe-core bytes')
    check(options.chromium.is_file(), 'supply a local Chromium executable')
    out = options.output.resolve()
    check(ROOT not in out.parents and ROOT != out, 'keep QA artifacts outside the release')
    out.mkdir(parents=True)
    sys.path.insert(0, str(ROOT))
    import core
    import server
    from playwright.sync_api import sync_playwright, expect

    report = dict(inputs={name:hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                          for name in ('browser_check.py', 'index.html', 'server.py', 'core.py',
                                       'snapshot.py', 'schema.sql', 'demo.json', 'desk.py', 'annual.py')},
                  playwright=importlib.metadata.version('playwright'), axe={}, overflow={},
                  script=str(options.axe.resolve()), errors=[], blocked_requests=0, passed=False)
    with tempfile.TemporaryDirectory(dir=out) as scratch:
        temp = Path(scratch)
        server.ROOT = temp
        server.DB = temp / 'active.sqlite'
        shutil.copyfile(ROOT / 'index.html', temp / 'index.html')
        for path, complete in [(server.DB, True), (temp / 'partial.sqlite', False)]:
            core.ingest(path, ROOT / 'demo.json', '2026-01-07', complete, kind='synthetic')
        with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
            origin = 'http://127.0.0.1:' + str(http.server_port)
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=str(options.chromium.resolve()),
                                                  headless=True, args=['--disable-background-networking'])
                    report['chromium'] = browser.version
                    ctx = browser.new_context(viewport={'width':1440, 'height':900},
                                              locale='en-US', service_workers='block')
                    def local(route):
                        if route.request.url in (origin + '/', origin + '/lookup'):
                            return route.continue_()
                        report['blocked_requests'] += 1
                        route.abort()
                    ctx.route('**/*', local)
                    page = ctx.new_page()
                    page.on('pageerror', lambda error: report['errors'].append(error.name))
                    exercise(page, origin, out, report, server, expect)
                    if options.annual_dir:
                        import desk
                        desk.configure(temp, options.annual_dir)
                        page.set_viewport_size({'width':390, 'height':844})
                        page.goto(origin + '/')
                        page.add_script_tag(path=str(options.axe.resolve()))
                        expect(page.locator('#ndc')).to_have_value('24385005452')
                        expect(page.locator('.notice')).to_contain_text('52 weekly snapshots')
                        page.locator('#compare-button').click()
                        pair = page.locator('#compare-output')
                        expect(pair.locator('.amount')).to_have_text('Unverified candidate 0.26341 per EA')
                        expect(pair.locator('[data-status=stale]')).to_have_count(1)
                        pair.locator('summary').first.click()
                        expect(pair).to_contain_text(core.ANNUAL_SHA)
                        expect(pair).to_contain_text('30465')
                        check(page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'annual overflow')
                        scan(page, 'annual', report)
                        page.locator('#ndc').fill('72495020105')
                        page.locator('#check-button').click()
                        expect(page.locator('#result [data-status=unmatched_or_uncovered]')).to_have_count(1)
                        expect(page.locator('.amount')).to_have_count(0)
                        page.locator('#ndc').fill('24385005452')
                        page.locator('#knowledge').fill('2026-12-29')
                        page.locator('#check-button').click()
                        expect(page.locator('#result [data-status=unavailable]')).to_have_count(1)
                        report['annual_checked'] = True
                    ctx.close()
                    browser.close()
                audit = [json.loads(s) for s in (temp / 'audit.log').read_text().splitlines()]
                check(all(set(e) == {'event','status','time'} for e in audit), 'unexpected audit fields')
                report['audit'] = [r['status'] for r in audit]
                check({'ok','stale','duplicate','conflict','unmatched_or_uncovered','unavailable','partial_evidence',
                       'unit_mismatch','denied','lookup_unavailable'} <= set(report['audit']),
                      'not all planned outcomes observed')
                check(not any(report['overflow'].values()), 'horizontal overflow')
                check(not any(a['violations'] for a in report['axe'].values()), 'axe violation')
                check(not report['errors'] and not report['blocked_requests'], 'unexpected browser activity')
                report['passed'] = True
            finally:
                http.shutdown()
                thread.join()
                report.pop('script', None)
                (out / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('Passed. See results.json for accessibility rules needing manual review.')


if __name__ == '__main__':
    main()
