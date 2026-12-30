"""End-to-end browser exercise using only local synthetic files and loopback HTTP."""
import hashlib, sys, json, tempfile, threading, traceback
from pathlib import Path
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright, expect
repo = Path(__file__).resolve().parent
sys.path.insert(0, str(repo))
import refresh_demo, batch_refresh, batch_admin

if len(sys.argv) not in (3, 4):
    sys.exit('Usage: python -I -B check_refresh_browser.py OUTPUT_DIRECTORY AXE_JS [CHROMIUM]')
out = Path(sys.argv[1]).resolve()
if repo == out or repo in out.parents:
    sys.exit('Keep browser evidence outside the checkout')
out.mkdir(exist_ok=False)
axe = Path(sys.argv[2]).read_text(encoding='utf-8')
chromium = sys.argv[3] if len(sys.argv) == 4 else None
report={'time':datetime.now(timezone.utc).isoformat(),'source':{name:hashlib.sha256((repo/name).read_bytes()).hexdigest() for name in ['batch_admin.py','batch_refresh.py','refresh_demo.py','batch_source.py','batch_csv.py','refresh.html','core.py','snapshot.py']},'failures':[]}
def test(b,w,h):
    info=report[str(w)]={'checks':[],'http':[],'axe':{},'overflow':{},'errors':[],'blocked':0}
    def check(value,label):
        if value: info['checks'].append(label)
        else: report['failures'].append([w,label])
    with tempfile.TemporaryDirectory() as d:
        inbox=Path(d)/'demo'
        spec=refresh_demo.write_example(inbox,1)
        store=batch_refresh.Store(Path(d)/'state',spec)
        with batch_admin.make_server(store) as http:
            base=f'http://127.0.0.1:{http.server_port}'
            t=threading.Thread(target=http.serve_forever,daemon=True)
            t.start()
            ctx=b.new_context(viewport={'width':w,'height':h},reduced_motion='reduce',service_workers='block')
            def local_only(route):
                if route.request.url.startswith(base+'/'):route.continue_()
                else:
                    info['blocked']+=1
                    route.abort()
            ctx.route('**/*',local_only)
            p=ctx.new_page()
            p.set_default_timeout(5000)
            p.on('pageerror',lambda ex:info['errors'].append(type(ex).__name__))
            p.on('response',lambda r:info['http'].append([r.url.removeprefix(base).split('?')[0],r.status]))
            loc=p.locator
            def audit(state):
                p.evaluate(axe)
                data=p.evaluate("""async () => {
                    let a=await axe.run(document,{runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}});
                    return {version:axe.version,passes:a.passes.length,violations:a.violations.map(v=>[v.id,v.nodes.map(n=>n.target).slice(0,4)]),incomplete:a.incomplete.map(x=>x.id)}
                }""")
                info['axe'][state]=data
                check(not data['violations'],state+' axe tags')
            def layout(state):
                info['overflow'][state]=p.evaluate('document.documentElement.scrollWidth-window.innerWidth')
                check(info['overflow'][state]<=0,state+' page width')
            def use(sel,expectation):
                loc(sel).press('Enter')
                expect(loc('#status')).to_contain_text(expectation)
                expect(loc('#refresh')).to_be_enabled()
            def lookup(service,knowledge,expected):
                loc('#effective').fill('2026-01-'+service)
                loc('#knowledge').fill('2026-01-'+knowledge)
                loc('#check-button').press('Enter')
                expect(loc('#result')).to_contain_text(expected)
                check(expected in loc('#result').inner_text(),'lookup '+service+'/'+knowledge+' '+expected)
            try:
                p.goto(base+'/admin',wait_until='domcontentloaded')
                expect(loc('#status')).to_contain_text('Status loaded')
                check(loc('#mode').inner_text()=='Off' and store.status()['active'] is None,'off and empty')
                use('#tick','skipped')
                check(store.status()['last_attempt'] is None,'disabled tick skipped')
                use('#refresh','promoted')
                first=store.status()['active']['sha256']
                expect(loc('#refresh')).to_be_focused()
                check(loc('#refresh').evaluate('e=>getComputedStyle(e).outlineStyle!=="none"'),'keyboard focus restored visibly')
                p.evaluate('window.scrollTo(0,0)')
                p.screenshot(path=out/f'{w}-imported.png',full_page=True)
                loc('summary').press('Enter')
                expect(loc('#digest')).to_be_visible()
                check(loc('#digest').inner_text().strip()==first and len(store.status()['history'])==1,'first refresh promoted')
                layout('imported')
                audit('imported')
                lookup('07','07','2.10 per EA')
                lookup('07','06','No snapshot')
                use('#refresh','unchanged')
                check(len(store.status()['history'])==1,'replay idempotent')
                loc('#enabled').press('Space')
                loc('#interval').fill('12')
                use('#save','enabled')
                check(loc('#mode').inner_text()=='On' and store.status()['interval_hours']==12,'enabled 12h')
                use('#tick','skipped')
                check(store.status()['events'][0]['outcome']=='skipped','pre-due tick skipped')
                loc('#enabled').press('Space')
                use('#save','disabled')
                check(loc('#mode').inner_text()=='Off' and not store.status()['enabled'],'disabled again')
                refresh_demo.write_example(inbox,2)
                (inbox/'release.csv').write_bytes(b'invalid')
                use('#refresh','Could not confirm')
                check(store.status()['active']['sha256']==first and 'failed' in loc('#events').inner_text(),'corrupt batch rejected and prior active')
                layout('failure')
                refresh_demo.write_example(inbox,2)
                use('#refresh','promoted')
                check(len(store.status()['history'])==2,'second refresh promoted')
                lookup('14','14','2.40 per EA')
                lookup('07','07','2.10 per EA')
                lookup('14','07','Only earlier evidence')
                layout('two releases')
                loc('#history button[data-sha256]').press('Enter')
                expect(loc('#rollback')).to_be_visible()
                check(loc('#rollback-digest').inner_text()==first,'rollback targets predecessor')
                layout('dialog')
                audit('dialog')
                p.keyboard.press('Escape')
                expect(loc('#rollback')).not_to_be_visible()
                check(len(store.status()['history'])==2,'escape cancels')
                loc('#history button[data-sha256]').press('Enter')
                use('#confirm-rollback','restored')
                check(store.status()['active']['sha256']==first and not store.status()['enabled'],'restored original and still off')
                lookup('14','14','Only earlier evidence')
                layout('restored')
                check(not info['errors'] and info['blocked']==0,'no JS errors or external requests')
            except Exception as e:
                report['failures'].append([w,type(e).__name__,traceback.extract_tb(e.__traceback__)[0].lineno])
                info['stop']={k:loc('#'+k).inner_text()[:140] for k in ('status','result','mode','freshness') if loc('#'+k).count()}
                p.screenshot(path=out/f'{w}-stopped.png',full_page=True)
            finally:
                ctx.close()
                http.shutdown()
                t.join(3)
try:
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=chromium,headless=True)
        report['chromium']=b.version
        for w,h in [(1360,900),(390,844)]: test(b,w,h)
        b.close()
finally:
    (out/'results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Failures',report['failures'])
    for k in ('1360','390'):
        v=report.get(k,{})
        print(k,len(v.get('checks',[])),v.get('axe'),v.get('stop'),v.get('overflow'))
sys.exit(bool(report['failures']))
