uv run python - <<'PY'
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    print(f"Playwright Chromium {browser.version} 已启动")
    browser.close()
PY
