"""Disposable local Next + FastAPI only. Provide a credentials file outside the repo."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

base="http://localhost:3223"
creds={r:(e,p) for r,e,p in (line.split() for line in Path(os.environ["KAARYA_TEST_ACCOUNTS"]).read_text().splitlines())}
expect.set_options(timeout=20000)

def button(p,name):
    return p.get_by_role("button",name=name,exact=True)

def click(p,name):
    button(p,name).click()

def check(p,label):
    print(width,label,flush=True)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth+1"),label
    p.screenshot(path=str(Path(os.environ["KAARYA_TEST_ACCOUNTS"]).parent/f"{width}-{label}.png"))

def login(role):
    p=b.new_page(viewport=dict(width=width,height=844),is_mobile=width<700,has_touch=width<700,reduced_motion="reduce")
    pages.append(p)
    p.set_default_navigation_timeout(120000)
    p.set_default_timeout(14000)
    p.on("pageerror",lambda e:errors.append(str(e)))
    p.route("https://**",lambda r:r.abort())
    p.goto(base+("/login" if role=="worker" else "/login?mode=admin"))
    p.locator("[name=email]").fill(creds[role][0])
    p.locator("#account-password").fill(creds[role][1])
    click(p,"Log in" if role=="worker" else "Open console")
    if role=="worker":
        p.wait_for_url(base+"/app/live")
        p.locator(".role-intro").wait_for(timeout=100000)
    else:
        p.locator(".ad-hero").wait_for(timeout=90000)
    check(p,role)
    return p

def open_task(p):
    p.locator(".ad-row").filter(has_text=title).first.click()
    p.locator(".ad-step").first.wait_for()
    check(p,"detail")

def submit(p,correct=False):
    click(p,"Fix observation" if correct else "Start with Mira")
    note=p.get_by_placeholder("Speak or type an observation")
    note.fill("Fitting count "+("13" if correct else "12"))
    click(p,"Record note")
    click(p,"Check evidence")
    if correct:
        p.get_by_role("button",name="Accept 13 from").first.click()
    else:
        click(p,"Confirm")
    click(p,"Complete step")
    click(p,"Resubmit for review" if correct else "Submit for review")
    expect(p.get_by_text("Submitted to your manager",exact=True).first).to_be_visible()
    check(p,"resubmitted" if correct else "submitted")

def journey():
    a=login("admin")
    click(a,"Workers")
    expect(a.locator(".ad-list")).to_contain_text("Ravi Kumar")
    check(a,"directory")
    click(a,"Assign task")
    a.get_by_label("Worker",exact=True).select_option(index=1)
    a.get_by_label("Checklist",exact=True).select_option(value="demo-0@1")
    a.get_by_label("Task title").fill(title)
    expect(a.get_by_label("Reviewer",exact=True)).to_have_count(0)
    a.get_by_label("Site",exact=True).fill("Test store")
    a.locator("[name=dueAt]").fill("2032-07-25T12:30")
    check(a,"assign")
    click(a,"Send assignment")
    expect(a.locator(".ad-list")).to_contain_text(title)
    w=login("worker")
    if not w.locator(".role-intro").get_by_text(title).count() and w.locator("select").count():
        option=w.locator("option").filter(has_text=title).first
        w.locator("select").first.select_option(value=option.get_attribute("value"))
    expect(w.locator(".role-intro")).to_contain_text(title)
    submit(w)
    r=a
    click(a,"Refresh console")
    click(r,"Submissions")
    open_task(r)
    click(r,"Request changes")
    r.get_by_label("Feedback to worker").fill("Recheck the count against the slip.")
    click(r,"Send feedback")
    expect(r.locator(".ad-success")).to_have_text("Changes requested")
    w.reload()
    expect(w.locator(".role-intro")).to_contain_text("Recheck the count")
    submit(w,True)
    click(r,"Refresh console")
    click(r,"Approve report")
    expect(r.get_by_label("Reviewer conclusion")).to_have_count(0)
    r.get_by_label("Feedback to worker").fill("Thanks for the correction.")
    click(r,"Confirm approval")
    expect(r.locator(".ad-success")).to_have_text("Report approved")
    check(r,"approved")
    with r.expect_download() as dl:
        click(r,"PDF report")
    assert dl.value.path().read_bytes().startswith(b"%PDF")
    w.reload()
    expect(w.locator(".space-status")).to_have_text("Approved")
    check(w,"complete")
    click(a,"Assignments")
    expect(a.locator(".ad-row").filter(has_text=title)).to_contain_text("Approved")
    click(a,"Analytics")
    check(a,"analytics")
    assert not errors,errors

with sync_playwright() as pw:
    b=pw.chromium.launch()
    for width in [1366,390]:
        import secrets
        title="Delivery QA "+secrets.token_hex(3)
        pages=[];errors=[]
        try:
            journey()
            print("PASS",width)
        except Exception:
            for p in pages:
                print(p.url,p.locator("body").inner_text()[-650:])
            print(errors)
            raise
        finally:
            for page in pages: page.context.close()
    b.close()
