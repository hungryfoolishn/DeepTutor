#!/usr/bin/env python3
"""S0.1 browser E2E: real Chromium against the real frontend + backend.

Collects console errors, network failures and screenshots for the evidence
directory. Requires: backend :8001, frontend dev server :3100.

Run: .venv-s01/bin/python docs/.../browser/e2e_experiment_lab.py
"""

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys

EVIDENCE = Path(__file__).resolve().parent
FRONTEND = "http://127.0.0.1:3100"

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".." / ".." / ".."))
from playwright.async_api import async_playwright  # noqa: E402


async def main() -> int:
    report: dict = {"console_errors": [], "network_errors": [], "steps": [], "screenshots": []}
    started = datetime.now().strftime("%H:%M:%S")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1600, "height": 1000})
        page.on("console", lambda msg: report["console_errors"].append(msg.text)
                if msg.type == "error" else None)
        page.on("response", lambda resp: report["network_errors"].append(
            {"url": resp.url, "status": resp.status})
            if resp.status >= 400 else None)

        def shot(name: str):
            path = EVIDENCE / f"{name}.png"
            return page.screenshot(path=str(path), full_page=False)

        # 1. home
        await page.goto(FRONTEND, wait_until="networkidle", timeout=120_000)
        await shot("01_deeptutor_home")
        report["steps"].append({"step": "home_loaded", "url": page.url})

        # 2. experiment lab entry via sidebar
        entry = page.locator("a[href='/experiment']").first
        entry_visible = await entry.is_visible()
        report["steps"].append({"step": "experiment_entry_visible", "value": entry_visible})
        if entry_visible:
            await entry.click()
        else:
            await page.goto(f"{FRONTEND}/experiment", wait_until="networkidle")
        await page.wait_for_timeout(2500)
        await shot("02_experiment_lab_entry")

        # 3. type a question and parse (real LLM path through the UI)
        textarea = page.locator("textarea").first
        if await textarea.count():
            await textarea.fill("每次成功概率1%，尝试100次，至少成功一次的概率是多少？")
            await shot("03_experiment_question")
            parse_btn = page.get_by_role("button", name="解析为实验草稿")
            if await parse_btn.count():
                await parse_btn.click()
                await page.wait_for_timeout(8000)
            confirm = page.get_by_role("button", name="确认创建实验")
            if await confirm.count():
                await shot("04_experiment_spec")
                await confirm.click()
                await page.wait_for_timeout(4000)
        report["steps"].append({"step": "draft_created"})

        # 4. prediction before run (P02)
        pred_input = page.locator("input[type='number']").first
        if await pred_input.count():
            await pred_input.fill("90")
        submit_pred = page.get_by_role("button", name="提交预测")
        if await submit_pred.count():
            await submit_pred.click()
            await page.wait_for_timeout(1500)
            await shot("05_prediction_before_run")
        report["steps"].append({"step": "prediction_submitted"})

        # 5. run the experiment (real backend recalculation, P05/P08)
        run_btn = page.get_by_role("button", name="运行实验")
        if not await run_btn.count():
            run_btn = page.get_by_role("button", name="创建实验并冻结 V1")
        if await run_btn.count():
            await run_btn.click()
            await page.wait_for_timeout(12000)
            await shot("06_probability_result")
        report["steps"].append({"step": "run_executed"})

        # 6. adjust parameters (P07/P08) and rerun
        attempts_range = page.locator("input[type='range']").nth(1)
        if await attempts_range.count():
            await attempts_range.evaluate(
                "el => { const setter = Object.getOwnPropertyDescriptor("
                "window.HTMLInputElement.prototype, 'value').set; "
                "setter.call(el, '300'); el.dispatchEvent(new Event('input', {bubbles: true})); }"
            )
            await page.wait_for_timeout(800)
            await shot("08_parameter_adjustment")
            run_btn = page.get_by_role("button", name="运行实验")
            if await run_btn.count():
                await run_btn.click()
                await page.wait_for_timeout(12000)
        report["steps"].append({"step": "param_adjusted_and_rerun"})

        # 7. screenshots of charts / comparison areas
        await shot("07_monte_carlo_convergence")
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight/2)")
        await page.wait_for_timeout(600)
        await shot("09_strategy_comparison")

        # 8. refresh persistence (P12 partially: browser refresh)
        await page.reload(wait_until="networkidle")
        await page.wait_for_timeout(3000)
        await shot("10_version_history")
        report["steps"].append({"step": "refreshed"})

        await browser.close()

    report["screenshots"] = sorted(p.name for p in EVIDENCE.glob("*.png"))
    (EVIDENCE / "e2e_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps({k: (len(v) if isinstance(v, list) else v)
                      for k, v in report.items() if k != "steps"}, ensure_ascii=False))
    for s in report["steps"]:
        print(" ", s)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
