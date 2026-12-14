"""Capture the same playground scenarios against two built UI packages."""

import argparse
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import expect, sync_playwright


def capture(browser, url, output):
    for theme, width in (("Light", 1120), ("Dark", 1120), ("Midnight", 390)):
        page = browser.new_page(
            viewport={"width": width, "height": 880},
            device_scale_factor=1,
            reduced_motion="reduce",
        )
        try:
            page.goto(url)
            page.get_by_label("Theme").select_option(label=theme)
            page.evaluate("document.fonts.ready")
            page.screenshot(path=output / f"{theme.lower()}.png", animations="disabled", full_page=True)
            if theme == "Dark":
                trigger = page.get_by_role("button", name="Review settings")
                trigger.click()
                expect(page.get_by_role("dialog")).to_be_visible()
                page.screenshot(path=output / "dialog.png", animations="disabled")
                page.keyboard.press("Escape")
                expect(page.get_by_role("dialog")).to_have_count(0)
                expect(trigger).to_be_focused()
                page.get_by_role("button", name="Name", exact=True).click()
                expect(page.get_by_role("columnheader", name="Name")).to_have_attribute(
                    "aria-sort", "ascending"
                )
                expect(page.get_by_role("row").nth(1)).to_contain_text("Document sync")
                page.get_by_role("button", name="Toggle loading").click()
                expect(page.get_by_role("table")).to_have_count(0)
                page.get_by_role("button", name="Toggle loading").click()
                expect(page.get_by_role("table")).to_be_visible()
        finally:
            page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_url")
    parser.add_argument("candidate_url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--channel", help="Use an installed browser channel, e.g. chrome")
    parser.add_argument("--accept-changes", action="store_true")
    args = parser.parse_args()
    baseline, candidate, diffs = (args.output / name for name in ("baseline", "candidate", "diff"))
    for folder in (baseline, candidate, diffs):
        folder.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        capture(browser, args.baseline_url, baseline)
        capture(browser, args.candidate_url, candidate)

    changes = []
    for name in ("light.png", "dark.png", "midnight.png", "dialog.png"):
        with Image.open(baseline / name) as before, Image.open(candidate / name) as after:
            if before.size != after.size:
                changes.append(f"{name}: {before.size} → {after.size}")
                continue
            diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
            if diff.getbbox():
                changes.append(name)
                diff.save(diffs / name)
    if changes:
        print("Visual changes: " + ", ".join(changes))
    else:
        print("All four screenshots match.")
    return int(bool(changes) and not args.accept_changes)


if __name__ == "__main__":
    raise SystemExit(main())
