"""Chromium against a local Next + FastAPI deployment with an empty test home."""

from pathlib import Path
import sys

from playwright.sync_api import sync_playwright


def main(url, out):
    out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1620, "height": 1030})
        page.set_default_timeout(45000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.on("pageerror", lambda err: print("pageerror", err.name, flush=True))
        page.on(
            "response",
            lambda r: (
                print(r.request.method, r.url.split("?")[0], r.status, flush=True)
                if "/api/experiment" in r.url
                else None
            ),
        )

        def shot(name):
            page.screenshot(path=out / (name + ".png"))

        def click(name):
            page.get_by_role("button", name=name, exact=True).first.click()

        try:
            page.goto(url + "/experiment", wait_until="domcontentloaded", timeout=120000)
            field = page.get_by_label("实验想法", exact=True)
            field.fill("每次成功率只有1%，最终成功的概率是多少？")
            click("生成草稿")
            page.get_by_text("你希望尝试多少次？").wait_for()
            shot("clarify")
            page.reload(wait_until="domcontentloaded")
            page.get_by_text("你希望尝试多少次？").wait_for()
            field.fill("100次")
            click("补充条件")
            page.get_by_text("确认假设并创建实验").wait_for()
            shot("draft")
            click("确认假设并创建实验")
            page.get_by_text("后台运行（需启动 Worker）").wait_for()
            shot("prediction")
            click("后台运行（需启动 Worker）")
            page.get_by_text("后台计算已完成").wait_for()
            page.wait_for_timeout(1200)
            shot("result")
            click("复制当前版本为草稿")
            page.get_by_text("取消草稿").wait_for()
            click("取消草稿")
            page.get_by_text("复制当前版本为草稿").wait_for()
            print("PASS")
        except Exception:
            shot("error")
            print(page.locator("body").inner_text()[:300])
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
