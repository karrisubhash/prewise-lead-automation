"""Record the demo: python demo/record.py (with the app running on :8765, token demo, empty database)."""
import os
import subprocess
import sys

from playwright.sync_api import sync_playwright

BASE = "http://localhost:8765"


def caption(page, text, ms=4500):
    page.evaluate("""t => { let d = document.getElementById('cap');
      if (!d) { d = document.createElement('div'); d.id = 'cap'; document.body.append(d);
        d.style.cssText = 'position:fixed;left:0;right:0;bottom:0;padding:14px 24px;background:#10233f;color:#fff;font:20px/1.4 system-ui;z-index:9'; }
      d.textContent = t; }""", text)
    page.wait_for_timeout(ms)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    context = browser.new_context(viewport={"width": 1280, "height": 720},
                                  record_video_dir="demo", record_video_size={"width": 1280, "height": 720})
    page = context.new_page()
    page.on("dialog", lambda d: d.accept("Yes, Thursday 4 pm works for a call."))
    page.goto(BASE)
    caption(page, "Lead automation: three sources, one pipeline. Source 1 is the website form.")
    page.fill("#name", "Priya Menon")
    page.fill("#email", "priya@menondental.in")
    page.fill("#company", "Menon Dental")
    page.type("#message", "We need more patient enquiries. Budget is around 80k a month and we want to start this month.", delay=25)
    page.check("#consent")
    page.click("text=Send")
    caption(page, "The visitor only sees a thank-you. The score is internal.", 3500)

    page.goto(BASE + "/dashboard")
    page.fill("#token", "demo")
    page.click("#load")
    caption(page, "Budget, urgency and a business email make this hot: handed to a person, no automated email.", 6000)
    page.set_input_files("#file", "sample/leads.csv")
    page.click("#import")
    caption(page, "Source 2: CSV import. The invalid row is rejected with its line number; spam is discarded.", 7000)
    subprocess.run([sys.executable, "send_webhook.py", BASE], check=True, env=os.environ)
    page.click("#load")
    caption(page, "Source 3: a signed webhook. This lead asked for a call, so it goes to a person.", 6000)

    neha = page.locator("#rows tr").filter(has_text="Orbit Foods")
    neha.get_by_text("History").click()
    page.wait_for_timeout(800)
    page.locator("#history").scroll_into_view_if_needed()
    caption(page, "A warm lead gets an automatic follow-up. Here it is a dry run; SMTP settings send it for real.", 8000)
    page.evaluate("window.scrollTo(0,0)")
    neha.get_by_text("Log reply").click()
    page.wait_for_timeout(1000)
    caption(page, "When the lead replies, follow-ups stop and a person takes over.", 5500)
    caption(page, "The model (or rules) only extracts facts; code scores them. Tests and design notes are in the repo.", 6000)
    video = page.video.path()
    context.close()
    browser.close()
    os.replace(video, "demo/demo.webm")
