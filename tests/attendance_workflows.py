"""Run with python tests/attendance_workflows.py. Needs Playwright + Chromium.
Routes all requests to synthetic fixtures. Never connects to production.
"""
import csv
import io
from pathlib import Path
import os
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
URL = "https://attendance.test/"
TODAY = "2026-12-25"
PEOPLE = [
    dict(id="staff1", name="An", role_title="Editor", active=True),
    dict(id="staff2", name="=Binh", role_title="Editor", active=True),
    dict(id="test", name="Test", role_title="Owner test", active=True),
]
SETTINGS = dict(company_name="Trộn Media", office_name="Studio", default_start="08:00:00",
                default_end="14:00:00", grace_minutes=5, office_radius_m=100, max_accuracy_m=30)

def shift(person, day, checkout=False):
    return dict(employee_id=person, employee_name=PEOPLE[0]["name"], work_date=day,
                check_in_at=day+"T01:00:00Z", check_out_at=(day+"T07:00:00Z" if checkout else None))

def fixture(s, body):
    att = [shift("staff1",day) for day in ["2026-12-09","2026-12-11","2026-12-20","2026-12-21"]]
    att += [shift("staff2","2026-12-17",True),shift("test","2026-12-19")]
    if s['today']:
        att.append(s['today'])
    corrections = [
        dict(id="fix1",employee_id="staff1",employee_name="An",work_date="2026-12-20",
             request_type="check_out",status="pending",reason="Thiếu giờ ra",proposed_check_out_time="14:00"),
        dict(id="fix2",employee_id="staff1",employee_name="An",work_date="2026-12-21",
             request_type="remote",status="approved",resolution="remote",reason="Làm ở nhà"),
    ]
    leave=[dict(id='leave1', employee_id='staff2', employee_name='=Binh',leave_date='2027-01-07',status='pending',reason='Off')]
    start=body.get('p_start',body.get('p_month','2026-12-01'))
    end=body.get('p_end',start[:7]+'-31')
    def subset(rows,field='work_date'):
        return [r for r in rows if start<=r[field]<=end and ('p_date' in body or 'p_start' in body or r['employee_id']=='staff1')]
    return dict(ok=True, server_now=TODAY+'T10:30:00Z',today=TODAY,start_date=start,end_date=end,
        selected_date=body.get('p_date', TODAY),employees=PEOPLE,employee=PEOPLE[0],settings=SETTINGS,
        attendance=subset(att),today_attendance=s['today'],schedules=[],leave_requests=subset(leave,'leave_date'),
        correction_requests=subset(corrections),work_reports=[],overrides=[],day_rows=[dict(**PEOPLE[0],status='working',attendance=s['today'])])

def route_request(route,s):
    req=route.request
    url=urlparse(req.url)
    if url.hostname=='attendance.test' and url.path in ('/index.html','/admin.html'):
        return route.fulfill(path=ROOT/'attendance'/url.path.lstrip('/'),content_type="text/html")
    if url.path.startswith('/rest/v1/rpc/'):
        method=url.path.split('/')[-1]
        body=req.post_data_json
        s['calls'].append(method)
        if method in ['employee_dashboard','admin_overview','admin_staff_calendar']:
            if s.get('fail_read'):
                return route.abort()
            result=fixture(s,body)
        elif method=='record_attendance':
            assert body['p_action'] in ('check_in','check_out')
            s['today']=shift('staff1',TODAY,body['p_action']=='check_out')
            if s.get('response_lost'):
                return route.abort()
            result=dict(ok=True, attendance=s['today'],distance_m=18)
        else:
            raise AssertionError('unexpected write '+method)
        return route.fulfill(json=result, headers={"Access-Control-Allow-Origin":"*"})
    route.abort()

def check_width(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),page.evaluate('document.documentElement.scrollWidth')

def run(browser,width):
    s=dict(today=shift('staff1',TODAY),calls=[])
    ctx=browser.new_context(viewport={"width":width,"height":850},timezone_id="America/Los_Angeles",
        permissions=['geolocation'],geolocation={'latitude':10.80,'longitude':106.60,'accuracy':12},service_workers='block')
    ctx.route("**/*",lambda route:route_request(route,s))
    page=ctx.new_page()
    page.set_default_timeout(4000)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.add_init_script("""{
      const RealDate=window.Date;
      window.Date=class extends RealDate {constructor(...args){super(...(args.length?args:['2026-12-25T10:30:00Z']))}};
      for(const key of ['tron-attendance-session-v1','tron-owner-session-v1'])localStorage.setItem(key,JSON.stringify({token:'test'}));
    }""")
    page.goto(URL+"index.html")
    q=page.locator
    expect(q('#checkOut')).to_be_enabled()
    expect(q('#checkIn')).to_be_disabled()
    expect(q('#inTime')).to_have_text("08:00")
    expect(q('#missingAlert .missing-item')).to_have_count(2)
    expect(q('#history')).to_contain_text('Đang làm')
    check_width(page)
    s['response_lost']=True
    page.evaluate("document.getElementById('checkOut').click();document.getElementById('checkOut').click()")
    expect(q('#actionMsg')).to_contain_text('đã ghi nhận')
    expect(q('#checkOut')).to_be_disabled()
    assert s['calls'].count('record_attendance')==1
    s.update(today=None,response_lost=False,fail_read=True)
    q('#syncButton').click()
    expect(q('#syncLabel')).to_contain_text('kiểm tra mạng')
    expect(q('#checkIn')).to_be_disabled()
    s.update(fail_read=False)
    q('#syncButton').click()
    expect(q('#checkIn')).to_be_enabled()
    q('#checkIn').click()
    expect(q('#actionMsg')).to_contain_text('Check In thành công')
    expect(q('#checkOut')).to_be_enabled()
    assert 'record_attendance_with_report' not in s['calls']
    page.goto(URL+'admin.html')
    expect(q('#mEmployees')).to_have_text('2')
    check_width(page)
    q('#overviewCycle').click()
    expect(q('#calendarStart')).to_have_value('2026-12-10')
    expect(q('#calendarEnd')).to_have_value('2027-01-09')
    for key in ['missing','waiting','waitingLeave']:
        expect(q('#count-'+key)).to_have_text('1')
    expect(q('#cycleDetails .cycle-row')).to_have_count(3)
    check_width(page)
    assert page.evaluate("cycleRange('2027-01-09')")=={'start':'2026-12-10','end':'2027-01-09'}
    assert page.evaluate("cycleRange('2027-01-10')")=={'start':'2027-01-10','end':'2027-02-09'}
    assert page.evaluate("cycleRange('2028-02-29')")=={'start':'2028-02-10','end':'2028-03-09'}
    with page.expect_download() as d:
        q('#cycleExport').click()
    raw=d.value.path().read_text(encoding='utf-8-sig')
    assert "'=Binh" in raw and '2026-12-09' not in raw and 'Test' not in raw and 'Đã duyệt remote' in raw
    q('#cyclePerson').select_option('staff1')
    expect(q('#count-waitingLeave')).to_have_text('0')
    with page.expect_download() as d:
        q('#cycleExport').click()
    raw=d.value.path().read_text(encoding='utf-8-sig')
    rows=list(csv.reader(io.StringIO(raw)))
    assert len(rows)==5 and all(r[1]=='An' for r in rows[1:])
    q('#cyclePerson').select_option('')
    q('[data-tab-target="leave"]').click()
    expect(q('#panel-leave')).to_be_visible()
    expect(q('#dataMonth')).to_have_value('2027-01')
    expect(q('#review-leave1')).to_be_focused()
    q('[data-tab="calendar"]').click()
    q('[data-tab-target="corrections"]').click()
    expect(q('#review-fix1')).to_be_focused()
    q('[data-tab="calendar"]').click()
    q('#cycleLast').click()
    expect(q('#calendarStart')).to_have_value('2026-11-10')
    expect(q('#count-waiting')).to_have_text('0')
    q('#calendarStart').fill('2027-02-10')
    expect(q('#cycleExport')).to_be_disabled()
    q('#calendarLoad').click()
    expect(q('#calendarSummary')).to_contain_text('Chọn đủ ngày')
    for name in ['attendance','schedules','reports','corrections','employees','leave','settings']:
        q('[data-tab="'+name+'"]').click()
        expect(q('#panel-'+name)).to_be_visible()
        check_width(page)
    q('[data-tab="attendance"]').click()
    expect(q('#attendanceList .attendance-row').first.locator('div').nth(2)).to_be_visible()
    assert not errors,errors
    assert s['calls'].count('record_attendance')==2
    ctx.close()
    print('OK',width)

if __name__=='__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"),headless=True)
        for width in (375,1280,320):
            run(browser,width)
        browser.close()
