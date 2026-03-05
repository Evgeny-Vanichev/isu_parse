#!/usr/bin/env python3
import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait


DEFAULT_PAGE_URL = "https://isu.ifmo.ru/pls/apex/f?p=2143:15"


@dataclass
class FetchResult:
    html_path: Path
    screenshot_path: Optional[Path]


def _wait(driver, seconds: int = 30) -> WebDriverWait:
    return WebDriverWait(driver, seconds)


def _click_first(driver, selectors: list[tuple[str, str]], timeout: int = 15) -> None:
    last_err: Optional[Exception] = None
    for by, sel in selectors:
        try:
            el = _wait(driver, timeout).until(EC.element_to_be_clickable((by, sel)))
            el.click()
            return
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("No selectors matched")


def _send_keys_first(driver, selectors: list[tuple[str, str]], keys: str, timeout: int = 15) -> None:
    last_err: Optional[Exception] = None
    for by, sel in selectors:
        try:
            el = _wait(driver, timeout).until(EC.visibility_of_element_located((by, sel)))
            el.clear()
            el.send_keys(keys)
            return
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("No input selectors matched")


def _ensure_auditory_mode(driver) -> None:
    # На странице 15 есть селект SCH_TYPE: "поаудитории" = value "3".
    try:
        sel = Select(driver.find_element(By.ID, "SCH_TYPE"))
        sel.select_by_value("3")
    except Exception:
        # Если не нашли — возможно ещё не залогинились/другая страница.
        return


def _select2_choose_value(driver, value: str) -> None:
    # В APEX поле SCH_ID2 — hidden input (id=SCH_ID2), поверх него select2.
    # Поддерживаем оба поколения select2 (v3/v4) по классам.

    # 1) Открыть dropdown
    _click_first(
        driver,
        selectors=[
            (By.CSS_SELECTOR, "#s2id_SCH_ID2"),  # select2 v3 container
            (By.CSS_SELECTOR, "span.select2-container"),
            (By.XPATH, "//label[@for='SCH_ID2']/following::span[contains(@class,'select2')][1]"),
            (By.XPATH, "//label[@for='SCH_ID2']/following::*[contains(@class,'select2')][1]"),
        ],
        timeout=20,
    )

    # 2) Ввести текст поиска
    _send_keys_first(
        driver,
        selectors=[
            (By.CSS_SELECTOR, "input.select2-input"),  # select2 v3
            (By.CSS_SELECTOR, "input.select2-search__field"),  # select2 v4
            (By.XPATH, "//input[contains(@class,'select2-input')]"),
            (By.XPATH, "//input[contains(@class,'select2-search__field')]"),
        ],
        keys=value,
        timeout=20,
    )

    # 3) Подождать результаты и выбрать первый
    # Часто достаточно ENTER.
    active_input = None
    for by, sel in [
        (By.CSS_SELECTOR, "input.select2-input"),
        (By.CSS_SELECTOR, "input.select2-search__field"),
    ]:
        try:
            active_input = driver.find_element(by, sel)
            break
        except NoSuchElementException:
            continue

    if active_input is None:
        raise RuntimeError("Select2 search input not found after opening dropdown")

    active_input.send_keys(Keys.ENTER)


def fetch_schedule_html(
    *,
    auditory: str,
    url: str,
    out_dir: Path,
    headless: bool,
    manual_login: bool,
    screenshot: bool,
    wait_seconds: int,
) -> FetchResult:
    out_dir.mkdir(parents=True, exist_ok=True)

    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--window-size=1400,900")
    options.add_argument("--disable-gpu")

    driver = webdriver.Chrome(options=options)

    try:
        driver.get(url)

        if manual_login:
            print("\n[selenium] Открыл страницу. Авторизуйся в окне Chrome вручную.")
            print("[selenium] Когда увидишь страницу расписания (форма с 'Найти'), вернись сюда и нажми Enter...\n")
            input()

        # Дождаться формы расписания
        _wait(driver, wait_seconds).until(EC.presence_of_element_located((By.ID, "wwvFlowForm")))
        _wait(driver, wait_seconds).until(EC.presence_of_element_located((By.ID, "SCH_TYPE")))

        _ensure_auditory_mode(driver)
        _select2_choose_value(driver, auditory)

        # Нажать "Найти" (id кнопки может меняться, поэтому ищем по тексту)
        _click_first(
            driver,
            selectors=[
                (By.XPATH, "//form[@id='wwvFlowForm']//button[contains(., 'Найти')]"),
                (By.XPATH, "//button[contains(., 'Найти')]"),
            ],
            timeout=20,
        )

        # Дождаться результата: таблица отчёта или строки report_column
        try:
            _wait(driver, wait_seconds).until(
                EC.any_of(
                    EC.presence_of_element_located((By.ID, "report_AUDITORY")),
                    EC.presence_of_element_located((By.CSS_SELECTOR, "tr.report_column")),
                )
            )
        except TimeoutException:
            # Даже если отчёт не появился, сохраняем что есть для дебага.
            pass

        html_path = out_dir / f"schedule_{auditory}.html"
        html_path.write_text(driver.page_source, encoding="utf-8")

        screenshot_path: Optional[Path] = None
        if screenshot:
            screenshot_path = out_dir / f"schedule_{auditory}.png"
            driver.save_screenshot(str(screenshot_path))

        return FetchResult(html_path=html_path, screenshot_path=screenshot_path)

    finally:
        driver.quit()


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch ISU auditory schedule HTML via Selenium (Chrome).")
    parser.add_argument("--auditory", required=True, help="Auditory number, e.g. 2138")
    parser.add_argument("--url", default=DEFAULT_PAGE_URL, help=f"Start page URL (default: {DEFAULT_PAGE_URL})")
    parser.add_argument("--out", default="selenium_out", help="Output directory")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headless")
    parser.add_argument(
        "--no-manual-login",
        action="store_true",
        help="Do not pause for manual login (only works if already logged-in session exists)",
    )
    parser.add_argument("--no-screenshot", action="store_true", help="Do not save screenshot")
    parser.add_argument("--wait", type=int, default=40, help="Wait timeout seconds")

    args = parser.parse_args()

    result = fetch_schedule_html(
        auditory=args.auditory,
        url=args.url,
        out_dir=Path(args.out),
        headless=args.headless,
        manual_login=not args.no_manual_login,
        screenshot=not args.no_screenshot,
        wait_seconds=args.wait,
    )

    print(f"[selenium] Saved HTML: {result.html_path}")
    if result.screenshot_path:
        print(f"[selenium] Saved screenshot: {result.screenshot_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
