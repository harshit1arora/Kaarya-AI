"""Exercise real animation and the main-thread fallback on a loopback Next server."""
import os
from playwright.sync_api import sync_playwright

url = "http://localhost:" + os.getenv("LANDING_PORT", "3186")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for width, fallback in [(1366, False), (390, False), (390, True)]:
        page = browser.new_page(viewport={"width":width, "height":820},
                                is_mobile=width < 600, has_touch=width < 600)
        page.set_default_timeout(90000)
        errors, requests = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        page.route("https://**", lambda r: r.abort())
        if fallback:
            page.add_init_script("window.OffscreenCanvas = undefined")
        page.add_init_script("""
          window.framesPainted = {drawImage:0, putImageData:0};
          for (const name in framesPainted) {
            const proto=CanvasRenderingContext2D.prototype, orig=proto[name];
            proto[name]=function(...args){
              if (this.canvas.width===400) framesPainted[name]++;
              return orig.apply(this,args);
            }
          }
        """)
        page.goto(url)
        name = "putImageData" if fallback else "drawImage"
        page.wait_for_function("key=>framesPainted[key]>2", arg=name,timeout=20000)
        canvas = page.locator(".studio-bust canvas")
        assert canvas.evaluate("c=>c.getContext('2d').getImageData(200,200,1,1).data[3]>0")
        page.evaluate("scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(900)
        before = page.evaluate("framesPainted")
        page.wait_for_timeout(450)
        assert before == page.evaluate("framesPainted")
        page.evaluate("scrollTo(0,0)")
        page.wait_for_function("([key,n])=>framesPainted[key]>n",arg=[name,before[name]])
        assert not errors, errors
        assert not any("/api/health" in r or "/api/reports" in r for r in requests)
        print("PASS",width,name,"animation, pause, resume, public requests",flush=True)
        page.close()
    browser.close()
