import os
import json
import time
import requests
from playwright.sync_api import sync_playwright

TARGET_URLS = [
    "https://www.sakucolle.sakurazaka46.com/challenge/5374ce37-b1d8-4a1b-b794-3a01caf5ff63/goods/bcec3ded-41ff-40dd-bf76-817d207e5a2a",
    "https://www.sakucolle.sakurazaka46.com/challenge/5374ce37-b1d8-4a1b-b794-3a01caf5ff63/goods/78e4a8c7-8dc1-48d5-86f6-d278c4720caf",
    "https://www.sakucolle.sakurazaka46.com/challenge/5374ce37-b1d8-4a1b-b794-3a01caf5ff63/goods/57b99d44-66d7-45d2-add0-67aac1504ab9",
    "https://www.sakucolle.sakurazaka46.com/challenge/5374ce37-b1d8-4a1b-b794-3a01caf5ff63/goods/2041bf4c-fde6-49d9-acbb-0a5416556e70",
]

SNAPSHOT_FILE = "snapshots.json"
WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
EMAIL = os.environ.get("SAKUCOLLE_EMAIL", "")
PASSWORD = os.environ.get("SAKUCOLLE_PASSWORD", "")


def notify(message: str):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}]\n{message}\n{'-' * 40}")
    if WEBHOOK_URL:
        try:
            requests.post(WEBHOOK_URL, json={"content": message[:1990]}, timeout=10)
        except Exception as e:
            print(f"Webhook error: {e}")


def load_snapshots() -> dict[str, dict[str, str]]:
    if os.path.exists(SNAPSHOT_FILE):
        with open(SNAPSHOT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_snapshots(snapshots: dict[str, dict[str, str]]):
    with open(SNAPSHOT_FILE, "w", encoding="utf-8") as f:
        json.dump(snapshots, f, ensure_ascii=False, indent=2)


def auto_login(page) -> bool:
    if not EMAIL or not PASSWORD:
        print("Missing SAKUCOLLE_EMAIL or SAKUCOLLE_PASSWORD.")
        return False

    try:
        page.wait_for_selector("#idpwLgid", timeout=10000)
        page.fill("#idpwLgid", EMAIL)
        page.fill("#idpwLgpw", PASSWORD)
        page.click('form.form-signin button[type="submit"]')

        page.wait_for_load_state("networkidle", timeout=15000)
        page.wait_for_timeout(1500)

        approve_btn = page.locator('input[name="trust"][type="submit"]')
        if approve_btn.count() > 0:
            print("Approval screen detected. Clicking 承認する...")
            approve_btn.click()
            # Wait until redirected back to sakucolle
            page.wait_for_url("**/*sakucolle.sakurazaka46.com/**", timeout=20000)
            page.wait_for_load_state("networkidle", timeout=15000)
            page.wait_for_timeout(2000)

        print(f"Post-login URL: {page.url}")
        return "/auth/" not in page.url.lower()
    except Exception as e:
        print(f"Auto-login failed: {e} (Current URL: {page.url})")
        return False


def fetch_all_prizes() -> tuple[bool, dict[str, tuple[str, dict[str, str]]]]:
    results = {}
    login_failed = False
    list_selector = 'ul[class*="list-challenge"] li'

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="ja-JP",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        page = context.new_page()

        for url in TARGET_URLS:
            try:
                page.goto(url, wait_until="networkidle", timeout=30000)

                try:
                    page.wait_for_selector(list_selector, timeout=15000)
                except Exception:
                    is_login_page = (
                        "auth/login" in page.url.lower()
                        or page.locator("#idpwLgid").count() > 0
                    )
                    if is_login_page:
                        print("Login required. Running auto-login...")
                        if auto_login(page):
                            page.goto(url, wait_until="networkidle", timeout=30000)
                            page.wait_for_selector(list_selector, timeout=15000)
                        else:
                            login_failed = True
                            break
                    else:
                        snippet = " ".join(page.locator("body").inner_text().split())[:300]
                        print(f"Prize list not found on {url}")
                        print(f"  -> Actual URL: {page.url}")
                        print(f"  -> Page text: {snippet}")
                        continue

                title_el = page.locator("main h2")
                prize_title = " ".join(title_el.inner_text().split()) if title_el.count() else url

                members = {}
                items = page.locator(list_selector)
                for i in range(items.count()):
                    spans = items.nth(i).locator("span")
                    if spans.count() >= 2:
                        name = spans.nth(0).inner_text().strip()
                        status = spans.nth(1).inner_text().strip()
                        members[name] = status

                results[url] = (prize_title, members)
            except Exception as e:
                snippet = " ".join(page.locator("body").inner_text().split())[:300]
                print(f"Error loading {url}: {e}")
                print(f"  -> Actual URL: {page.url}")
                print(f"  -> Page text: {snippet}")

        browser.close()

    return login_failed, results


def main():
    snapshots = load_snapshots()
    login_failed, results = fetch_all_prizes()

    if login_failed:
        notify("⚠️ Sakucolle auto-login failed on GitHub Actions! Check your credentials or workflow logs.")
        return

    updated = False

    for url, (title, current_members) in results.items():
        if url not in snapshots:
            snapshots[url] = current_members
            updated = True
            in_stock = [f"{m} ({s})" for m, s in current_members.items() if s != "終了"]
            print(f"Initialized: {title} ({len(in_stock)}/{len(current_members)} left)")
        else:
            prev_members = snapshots[url]
            changes = []

            for member, new_status in current_members.items():
                old_status = prev_members.get(member, "N/A")
                if old_status != new_status:
                    changes.append(f"• {member}: {old_status} → {new_status}")

            if changes:
                snapshots[url] = current_members
                updated = True
                change_text = "\n".join(changes)
                notify(f"🚨 **{title}**\n{change_text}\n{url}")
            else:
                print(f"{title}: No changes.")

    if updated:
        save_snapshots(snapshots)


if __name__ == "__main__":
    main()
