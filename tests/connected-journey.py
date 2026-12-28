"""Run the manager and worker journey against the real Next app and FastAPI backend.

Starts both servers with a temporary database, files and accounts, then removes them.
Run from the repository root after npm ci, with backend/requirements.txt and playwright installed.
Stop any other `next dev` for this folder first. KAARYA_TEST_BROWSER can name an installed Chromium.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE, API = "http://localhost:3224", "http://localhost:8124"
PASSWORD = secrets.token_urlsafe(18)
# One step for every kind of evidence and answer a checklist can ask for.
PACK = dict(
    id="ci-delivery", version="1", title="CI delivery check", organizer="CI", taskType="Electrician", synthetic=True,
    steps=[
        dict(id="label", order=1, title="Read the label", instruction="Photograph the carton label.", fieldIds=["model"],
             evidenceRequired=[dict(type="photo", label="Label", min=1)]),
        dict(id="slip", order=2, title="Read the slip", instruction="Photograph the packing slip.", fieldIds=["listed"],
             evidenceRequired=[dict(type="document", label="Slip", min=1)], dependsOn=["label"]),
        dict(id="count", order=3, title="Count the boxes", instruction="Say how many boxes you see.",
             fieldIds=["seen", "seal"], dependsOn=["slip"])],
    fields=[
        dict(id="model", label="Model code", type="text", required=True, stepId="label", sourceKind="reported"),
        dict(id="listed", label="Listed boxes", type="number", required=True, stepId="slip"),
        dict(id="seen", label="Boxes received", type="number", required=True, stepId="count"),
        dict(id="seal", label="Packaging", type="enum", enumOptions=["Intact", "Damaged"], required=True, stepId="count",
             sourceKind="reported")],
    calculations=[dict(id="gap", label="Count minus record", expression="seen - listed", inputs=["seen", "listed"])])


def start(command, cwd, env, log):
    group = {} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, **group)


def stop(process):
    if process.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=20)


def ready(url, process):
    for _ in range(90):
        if process.poll() is not None:
            raise RuntimeError(f"Server for {url} stopped")
        try:
            return urllib.request.urlopen(url, timeout=60).status
        except OSError:
            time.sleep(1)
    raise RuntimeError(f"{url} did not start")


def click(page, name):
    page.get_by_role("button", name=name, exact=True).first.click()


def send(page, action):
    """Run an action and require the backend to accept it."""
    with page.expect_response(lambda r: r.url.startswith(API) and r.request.method == "POST") as answer:
        action()
    assert answer.value.ok, f"{answer.value.status} {answer.value.url}: {answer.value.text()[:300]}"


def lose_first_reply(page, pattern):
    """The server saves the first change, but the phone never hears back."""
    lost = []

    def handle(route):
        if route.request.method != "POST" or lost:
            return route.continue_()
        lost.append(route.request.url)
        route.fetch()
        route.abort()
    page.route(pattern, handle)
    return lost


def fits(page, label):
    extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert extra <= 1, f"{label} is {extra}px too wide"


def picture(page, text):
    data = page.evaluate("""text => {
      const c = document.createElement("canvas"); c.width = 900; c.height = 700;
      const x = c.getContext("2d"); x.fillStyle = "#eee"; x.fillRect(0, 0, 900, 700);
      x.fillStyle = "#333"; x.font = "bold 52px sans-serif";
      for (let y = 72; y < 700; y += 92) x.fillText(text, 40, y);
      return Array.from(atob(c.toDataURL().split(",")[1]), v => v.charCodeAt(0)) }""", text)
    return dict(name=re.sub(r"\W+", "-", text) + ".png", mimeType="image/png", buffer=bytes(data))


def hydrated(page):
    page.wait_for_function("document.documentElement.dataset.largeText !== undefined")


def answer(page, label, value):
    """Confirm the value read from the evidence, or enter it against the newest source."""
    field = page.locator(".rounded-lg.border.p-3").filter(has=page.get_by_text(label, exact=True)).last
    accept = field.get_by_role("button", name=re.compile(f"^Accept {re.escape(value)} "))
    confirm = field.locator("div").filter(has_text=value).get_by_role("button", name="Confirm", exact=True)
    if not accept.count() and not confirm.count():
        entry = field.get_by_label(label, exact=True)
        if entry.evaluate("e => e.tagName") == "SELECT":
            entry.select_option(value)
        else:
            entry.fill(value)
        proof = field.get_by_label("Proof for " + label)
        proof.select_option(proof.locator("option").last.get_attribute("value"))
        send(page, lambda: click(field, "Add from proof"))
        expect(accept.or_(confirm).first).to_be_visible()
    send(page, lambda: accept.or_(confirm).first.click())
    expect(field).to_contain_text("confirmed")


def step(page, instruction, values, photo=None, note=None):
    back = page.get_by_role("button", name="Return to Copilot")
    if back.count():
        back.click()
    if instruction:
        expect(page.locator(".room-caption")).to_contain_text(instruction)
    fits(page, "companion")
    if photo:
        send(page, lambda: page.locator(".voice-room input[type=file]").set_input_files(picture(page, photo)))
    else:
        page.get_by_placeholder("Speak or type an observation").fill(note)
        # Written without a connection, sent when it returns.
        page.context.set_offline(True)
        click(page, "Record note")
        expect(page.get_by_text("Saved on this device")).to_be_visible()
        send(page, lambda: page.context.set_offline(False))
        expect(page.get_by_text("Your saved work has been sent")).to_be_visible()
    click(page, "Check evidence")
    for label, value in values.items():
        answer(page, label, value)
    fits(page, "task details")
    send(page, lambda: click(page, "Complete step"))


def journey(browser, worker_width, manager_width):
    title = "Delivery " + secrets.token_hex(3)
    name = "Worker " + secrets.token_hex(3)
    errors = []

    def open_page(width):
        page = browser.new_context(viewport=dict(width=width, height=844), has_touch=width < 700,
                                   is_mobile=width < 700).new_page()
        page.set_default_timeout(20000)
        page.set_default_navigation_timeout(90000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        return page

    def open_task():
        click(manager, "Submissions")
        click(manager, "Refresh console")
        manager.locator(".ad-row").filter(has_text=title).first.click()
        manager.locator(".ad-step").first.wait_for()

    worker, manager = open_page(worker_width), open_page(manager_width)
    try:
        worker.goto(SITE + "/login?mode=signup")
        hydrated(worker)
        worker.locator("[name=name]").fill(name)
        worker.locator("[name=email]").fill(secrets.token_hex(6) + "@example.invalid")
        worker.locator("#account-password").fill(PASSWORD)
        click(worker, "Create account")
        worker.wait_for_url(SITE + "/setup")
        hydrated(worker)
        for choice in ("Electrician", "Prefer not to say"):
            click(worker, choice)
            click(worker, "Continue")
        for group in (".character", ".voice"):
            worker.locator(group + " button").first.click()
            click(worker, "Continue")
        worker.locator(".guidance button").last.click()
        click(worker, "Open my workspace")
        expect(worker.get_by_text("New tasks from your manager")).to_be_visible(timeout=60000)

        manager.goto(SITE + "/login?mode=admin")
        hydrated(manager)
        manager.locator("[name=email]").fill("admin@kaarya.test")
        manager.locator("#account-password").fill(PASSWORD)
        click(manager, "Open console")
        manager.locator(".ad-hero").wait_for(timeout=60000)
        click(manager, "Templates")
        if not manager.locator(".ad-list").get_by_text(PACK["title"]).count():
            manager.locator("[name=file]").set_input_files(
                dict(name="pack.json", mimeType="application/json", buffer=json.dumps(PACK).encode()))
            send(manager, lambda: click(manager, "Import pack"))
            expect(manager.locator(".ad-list")).to_contain_text(PACK["title"])
        click(manager, "Workers")
        click(manager, "Assign task")
        for label, text in (("Worker", name), ("Checklist", PACK["title"])):
            select = manager.get_by_label(label, exact=True)
            select.select_option(select.locator("option").filter(has_text=text).get_attribute("value"))
        manager.get_by_label("Task title").fill(title)
        fits(manager, "assign form")
        send(manager, lambda: click(manager, "Send assignment"))

        # Arrives without a reload.
        expect(worker.locator(".role-intro")).to_contain_text(title, timeout=45000)
        worker.locator(".role-intro .space-action").click()
        lost = lose_first_reply(worker, API + "/**/evidence")
        step(worker, "Photograph the carton label", {"Model code": "SW-6A"}, photo="Model code: SW-6A")
        assert len(lost) == 1  # the count of two photos below shows the retry did not save it twice
        step(worker, "Photograph the packing slip", {"Listed boxes": "24"}, photo="Listed boxes: 24")
        step(worker, "Say how many boxes", {"Boxes received": "22", "Packaging": "Intact"}, note="Boxes received: 22")
        expect(worker.locator(".rb-book")).to_contain_text(re.compile(r"Count minus record\s*-2"))
        send(worker, lambda: click(worker, "Submit for review"))
        expect(worker.get_by_text("Submitted to your manager").first).to_be_visible()

        open_task()
        facts = manager.locator(".ad-fact")
        for label, value in (("Model code", "SW-6A"), ("Listed boxes", "24"), ("Boxes received", "22"),
                             ("Packaging", "Intact"), ("Count minus record", "-2")):
            expect(facts.filter(has_text=label)).to_contain_text(value)
        expect(manager.locator(".ad-proof img")).to_have_count(2)
        fits(manager, "submission")
        click(manager, "Request changes")
        manager.locator("select[name=stepId]").select_option("label")
        manager.get_by_label("Feedback to worker").fill("Check the code again")
        send(manager, lambda: click(manager, "Send feedback"))

        expect(worker.get_by_text("Check the code again").first).to_be_visible(timeout=45000)
        fix = worker.get_by_role("button", name="Fix observation", exact=True)
        if fix.count():
            fix.click()
        step(worker, None, {"Model code": "SW-6B"}, photo="Model code: SW-6B")
        send(worker, lambda: click(worker, "Resubmit for review"))

        open_task()
        expect(facts.filter(has_text="Model code")).to_contain_text("SW-6B")
        click(manager, "Approve report")
        manager.get_by_label("Feedback to worker").fill("Thanks")
        send(manager, lambda: click(manager, "Confirm approval"))
        expect(manager.locator(".ad-success")).to_have_text("Report approved")
        with manager.expect_download() as download:
            click(manager, "PDF report")
        assert download.value.path().read_bytes().startswith(b"%PDF")
        expect(worker.get_by_text("Your manager has reviewed the report").first).to_be_visible(timeout=45000)
        fits(worker, "approved report")
        assert not errors, errors
    except Exception:
        for page in (worker, manager):
            print("--", page.url, re.sub(r"\s+", " ", page.locator("body").inner_text())[-900:], errors)
        raise
    finally:
        worker.context.close()
        manager.context.close()


def main():
    salt = secrets.token_hex(16)
    verifier = hashlib.scrypt(PASSWORD.encode(), salt=salt.encode(), n=16384, r=8, p=1, dklen=64).hex()
    clean = {k: v for k, v in os.environ.items() if not k.startswith(
        ("KAARYA_", "KARYA_", "NEXT_PUBLIC_", "GOOGLE_", "SARVAM_", "BLOB_", "SUPABASE_", "UPSTASH_", "DATABASE_"))}
    clean["KAARYA_BRIDGE_SECRET"] = secrets.token_hex(32)
    with tempfile.TemporaryDirectory(prefix="kaarya-connected-", ignore_cleanup_errors=True) as work:
        work = Path(work)
        backend = {**clean, "DATABASE_URL": "sqlite:///" + (work / "test.db").as_posix(),
                   "LOCAL_STORAGE_DIR": str(work / "objects"), "FRONTEND_ORIGIN": SITE, "SARVAM_API_KEY": "", "GROK_API_KEYS": ""}
        site = {**clean, "NEXT_PUBLIC_BACKEND_URL": API, "KAARYA_LOCAL_DATA": str(work / "accounts"),
                "KARYA_SESSION_SECRET": secrets.token_hex(32), "KAARYA_ADMIN_VERIFIER": f"{salt}:{verifier}",
                "SARVAM_API_KEY": "", "NEXT_TELEMETRY_DISABLED": "1"}
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend", env=backend, check=True)
        servers = []
        with open(work / "servers.log", "w+", encoding="utf8", errors="replace") as log:
            try:
                servers.append(start([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8124"],
                                     ROOT / "backend", backend, log))
                servers.append(start(["node", "node_modules/next/dist/bin/next", "dev", "-p", "3224"], ROOT, site, log))
                ready(API + "/health", servers[0])
                for path in ("/login", "/setup", "/app/live", "/admin"):
                    ready(SITE + path, servers[1])
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.environ.get("KAARYA_TEST_BROWSER"))
                    for worker_width, manager_width in ((390, 1366), (1366, 390)):
                        journey(browser, worker_width, manager_width)
                        print(f"PASS worker {worker_width}px, manager {manager_width}px", flush=True)
                    browser.close()
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read()[-3000:])
                raise
            finally:
                for server in servers:
                    stop(server)


main()
