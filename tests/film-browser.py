"""Local desktop and mobile checks for the landing-page walkthrough."""
import os
from playwright.sync_api import sync_playwright, expect

url = "http://localhost:"+os.getenv("LANDING_PORT","3186")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for width in [1366,390,320]:
        mobile = width < 700
        page = browser.new_page(viewport={"width":width,"height":844 if width!=320 else 660},
            is_mobile=mobile,has_touch=mobile,reduced_motion="reduce" if width==320 else "no-preference")
        errors = []
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.set_default_timeout(90000)
        assert page.goto(url).ok
        page.wait_for_function("document.documentElement.dataset.largeText!==undefined")
        page.get_by_role("link", name="Watch demo").click()
        film = page.locator("#demo")
        def press(name):
            film.get_by_role("button",name=name,exact=True).click()
        def check(label):
            assert film.evaluate("e=>e.scrollWidth<=e.clientWidth+1"),label
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            assert film.locator(".film-caption").evaluate("e=>getComputedStyle(e).opacity>0.9")
            if os.getenv("FILM_SHOTS"):
                film.screenshot(path=f"../demo-{width}-{label}.png")
        if width==320:
            expect(film).to_have_attribute("data-running","false")
        else:
            expect(film).to_have_attribute("data-running","true")
            page.wait_for_timeout(1500)
            press("Pause demo")
        check("Capture")
        clock = film.locator(".film-clock").inner_text()
        page.wait_for_timeout(1100)
        assert clock == film.locator(".film-clock").inner_text()
        for label in ["Count","Compare","Review","Approve"]:
            press(label)
            check(label)
        if width == 1366:
            press("Capture")
        press("Play demo")
        if width == 1366:
            for label in ["Count","Compare","Review","Approve"]:
                expect(film.get_by_role("button",name=label,exact=True)).to_have_attribute("aria-pressed","true",timeout=11000)
        expect(film.get_by_role("button",name="Replay demo")).to_be_visible(timeout=15000)
        press("Replay demo")
        expect(film.locator("h2")).to_contain_text("slip")
        page.evaluate("scrollTo(0,document.body.scrollHeight)")
        expect(film).to_have_attribute("data-running","false")
        assert not errors,errors
        print("PASS",width,flush=True)
        page.close()
    browser.close()
