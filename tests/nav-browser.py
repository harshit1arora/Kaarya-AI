"""Landing navigation direction, keyboard access and scroll stability."""
import os
from playwright.sync_api import sync_playwright, expect

url = os.getenv("NAV_TEST_URL", "http://localhost:3186/")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for width in (1366, 390, 320):
        page = browser.new_page(viewport={"width": width, "height": 820},
            has_touch=width<600, is_mobile=width<600,
            reduced_motion="reduce" if width==320 else "no-preference")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        assert page.goto(url, timeout=90000).ok
        page.wait_for_function("document.documentElement.dataset.largeText!==undefined")
        header = page.locator(".landing-float")
        def check(hidden):
            expect(header).to_have_attribute("data-tucked", str(hidden).lower())
            edge = "bottom <= 0" if hidden else "top >= 0"
            page.wait_for_function("document.querySelector('.landing-float').getBoundingClientRect()."+edge,timeout=4000)
        check(False)
        page.evaluate("scrollTo(0,450)")
        check(True)
        page.evaluate("scrollBy(0,-2)")
        page.wait_for_timeout(100)
        check(True)
        page.evaluate("scrollBy(0,-40)")
        check(False)
        page.evaluate("scrollBy(0,200)")
        check(True)
        page.keyboard.press("Tab")
        page.wait_for_function("document.querySelector('.landing-float').getBoundingClientRect().top >= 0",timeout=4000)
        page.evaluate("document.activeElement.blur();scrollTo(0,0)")
        check(False)
        page.get_by_role("link",name="Watch demo").click()
        check(True)
        page.evaluate("scrollBy(0,-60)")
        check(False)
        assert not errors,errors
        print("PASS",width,flush=True)
        page.close()
    browser.close()
