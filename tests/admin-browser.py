"""Disposable local Next + FastAPI only. Provide a credentials file outside the repo."""
import os, json, secrets
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

base="http://localhost:3223"
creds={r:(e,p) for r,e,p in (line.split() for line in Path(os.environ["KAARYA_TEST_ACCOUNTS"]).read_text().splitlines())}
expect.set_options(timeout=45000)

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
    p.set_default_timeout(45000)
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
    if not correct:
        # A form and a photographed document must remain distinct on the same step.
        picker=p.get_by_label("Evidence type")
        picker.select_option("form")
        receipt=b.new_page(viewport={"width":640,"height":480})
        receipt.set_content("<style>body{background:#ddd}</style><h1>Practice delivery</h1>" + "<p>Example fitting receipt</p>"*12)
        pdf=receipt.pdf()
        p.get_by_label("Attach form",exact=True).set_input_files(dict(name="slip.pdf", mimeType="application/pdf",buffer=pdf))
        replace=p.get_by_label("Replace form")
        replace.wait_for()
        replace.set_input_files(dict(name="revised.pdf",mimeType="application/pdf",buffer=pdf))
        expect(p.get_by_text("Replaced by a newer source").first).to_be_visible()
        picker.select_option("document")
        img=receipt.screenshot(type="jpeg")
        receipt.close()
        p.get_by_label("Attach document",exact=True).set_input_files(dict(name="delivery.jpg",mimeType="image/jpeg",buffer=img))
        p.get_by_label("Replace document").wait_for()
    if correct:
        # Simulate a lost response *after* the server committed the correction.
        def lose_response(route):
            assert route.fetch().ok
            route.abort()
        p.route("**/conflicts/*/resolve",lose_response,times=1)
        p.get_by_role("button",name="Accept 13 from").first.click()
        expect(p.get_by_text("The record changed.",exact=False).first).to_be_visible()
    else:
        click(p,"Confirm")
    click(p,"Complete step")
    click(p,"Resubmit for review" if correct else "Submit for review")
    expect(p.get_by_text("Submitted to your manager",exact=True).first).to_be_visible()
    check(p,"resubmitted" if correct else "submitted")
    click(p,"Back to dashboard")

def journey():
    a=login("admin")
    w=login("worker")
    a.bring_to_front()
    click(a,"Templates")
    spec=dict(id="qa-"+secrets.token_hex(5),version="1",title=title,taskType="Plumber",synthetic=True,
              steps=[dict(id="count",order=1,title="Record the count",instruction="Record the fitting count.",
                          fieldIds=["count"],evidenceRequired=[dict(type=k,label=k,min=1) for k in ("form","document")])],
              fields=[dict(id="count",stepId="count",label="Fitting count",type="number",required=True,sourceKind="reported")])
    a.get_by_label("Organizer pack").set_input_files(dict(name="practice.json",mimeType="application/json",buffer=json.dumps(spec).encode()))
    click(a,"Import pack")
    expect(a.locator(".ad-success")).to_have_text("Template published")
    click(a,"Workers")
    expect(a.locator(".ad-list")).to_contain_text("Ravi Kumar")
    check(a,"directory")
    click(a,"Assign task")
    a.get_by_label("Worker",exact=True).select_option(index=1)
    a.get_by_label("Checklist",exact=True).select_option(value=spec["id"]+"@1")
    a.get_by_label("Task title").fill(title)
    expect(a.get_by_label("Reviewer",exact=True)).to_have_count(0)
    a.get_by_label("Site",exact=True).fill("Test store")
    a.locator("[name=dueAt]").fill("2032-07-25T12:30")
    check(a,"assign")
    empty=w.get_by_text("No assignments yet",exact=True).count()>0
    click(a,"Send assignment")
    expect(a.locator(".ad-list")).to_contain_text(title)
    w.bring_to_front()
    w.evaluate("window.dispatchEvent(new Event('focus'))")
    if not empty:
        alert=w.locator(".assignment-update").filter(has_text=title)
        expect(alert).to_be_visible()
        click(alert,"Open assignment")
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
    w.bring_to_front()
    w.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(w.locator(".role-intro")).to_contain_text("Recheck the count")
    submit(w,True)
    r.bring_to_front()
    r.evaluate("window.dispatchEvent(new Event('focus'))")
    click(r,"View latest report")
    click(r,"Approve report")
    expect(r.get_by_label("Reviewer conclusion")).to_have_count(0)
    r.get_by_label("Feedback to worker").fill("Thanks for the correction.")
    click(r,"Confirm approval")
    expect(r.locator(".ad-success")).to_have_text("Report approved")
    check(r,"approved")
    with r.expect_download() as dl:
        click(r,"PDF report")
    assert dl.value.path().read_bytes().startswith(b"%PDF")
    expect(r.get_by_text("revised.pdf",exact=False).first).to_be_visible()
    expect(r.get_by_text("delivery.jpg",exact=False).first).to_be_visible()
    w.bring_to_front()
    w.evaluate("window.dispatchEvent(new Event('focus'))")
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
