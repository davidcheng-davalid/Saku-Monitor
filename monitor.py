import os
import json
import time
import requests
from playwright.sync_api import sync_playwright

GOODS_LIST_URL = "https://www.sakucolle.sakurazaka46.com/challenge/5374ce37-b1d8-4a1b-b794-3a01caf5ff63/goods"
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
            page.wait_for_url("**/*sakucolle.sakurazaka46.com/**", timeout=30000)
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
    btn_selector = 'a:has-text("残り賞品の詳細を見る"), button:has-text("残り賞品の詳細を見る")'
    list_selector = 'ul[class*="list-challenge"] li'

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="chromium")
        context = browser.new_context(
            locale="ja-JP",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        page = context.new_page()

        # Log background API calls and any 4xx/5xx errors
        def log_response(res):
            if "/api/proxy/auth/login" in res.url:
                try:
                    data = res.json()
                    # Print keys and non-sensitive status info only
                    safe = {k: ("<redacted>" if "token" in k.lower() else v) for k, v in data.items()} if isinstance(data, dict) else str(data)[:200]
                    print(f"  [AUTH] {res.status} {res.url} -> {safe}")
                except Exception:
                    print(f"  [AUTH] {res.status} {res.url} -> {res.text()[:200]}")
            elif res.status >= 400 and "sakucolle.sakurazaka46.com" in res.url:
                try:
                    body = res.text()[:200]
                except Exception:
                    body = "<unreadable>"
                print(f"  [NET] {res.status} {res.url} -> {body}")

        try:
            page.goto(GOODS_LIST_URL, wait_until="networkidle", timeout=30000)

            if "auth/login" in page.url.lower() or page.locator("#idpwLgid").count() > 0:
                print("Login required. Running auto-login...")
                if not auto_login(page):
                    browser.close()
                    return True, {}
                page.goto("https://www.sakucolle.sakurazaka46.com/mypage", wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(2000)
                page.goto(GOODS_LIST_URL, wait_until="networkidle", timeout=30000)

            # Give Next.js/React a moment to finish hydrating click handlers
            page.wait_for_timeout(2000)

            detail_buttons = page.locator(btn_selector)
            if detail_buttons.count() == 0:
                detail_buttons = page.get_by_text("残り賞品の詳細を見る")

            detail_buttons.first.wait_for(state="visible", timeout=15000)
            total_prizes = detail_buttons.count()
            print(f"Found {total_prizes} prize tiers on /goods.")

            for idx in range(total_prizes):
                if idx > 0:
                    page.goto(GOODS_LIST_URL, wait_until="networkidle", timeout=30000)
                    page.wait_for_timeout(1500)
                    detail_buttons.first.wait_for(state="visible", timeout=15000)

                btn = detail_buttons.nth(idx)
                btn.scroll_into_view_if_needed()
                btn.click()

                # Wait for URL to leave /goods (if not, try a direct JS click)
                try:
                    page.wait_for_url("**/goods/*", timeout=8000)
                except Exception:
                    print(f"Standard click on tier {idx + 1} did not navigate. Retrying with JS click...")
                    btn.evaluate("el => el.click()")
                    try:
                        page.wait_for_url("**/goods/*", timeout=8000)
                    except Exception:
                        html = btn.evaluate("el => el.outerHTML")
                        print(f"Tier {idx + 1} still stayed on {page.url}. Button HTML: {html}")
                        continue

                page.wait_for_selector(list_selector, timeout=15000)

                current_url = page.url
                title_el = page.locator("main h2")
                prize_title = " ".join(title_el.inner_text().split()) if title_el.count() else f"Prize {idx + 1}"

                members = {}
                items = page.locator(list_selector)
                for i in range(items.count()):
                    spans = items.nth(i).locator("span")
                    if spans.count() >= 2:
                        name = spans.nth(0).inner_text().strip()
                        status = spans.nth(1).inner_text().strip()
                        members[name] = status

                results[current_url] = (prize_title, members)

        except Exception as e:
            print(f"Error while scraping prizes: {e} (Current URL: {page.url})")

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
            summary = ", ".join(in_stock) if in_stock else "All 終了"
            print(f"Initialized: {title} -> {summary}")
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
