from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, List, Dict
import time

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait


DEFAULT_PAGE_URL = "https://isu.ifmo.ru/pls/apex/f?p=2143:15"


@dataclass
class SeleniumClientOptions:
    url: str = DEFAULT_PAGE_URL
    headless: bool = False
    wait_seconds: int = 40
    manual_login: bool = True
    profile_dir: Optional[Path] = Path(".chrome_profile")


class SeleniumISUScheduleClient:
    def __init__(self, options: SeleniumClientOptions):
        self.options = options
        self._driver: Optional[webdriver.Chrome] = None

    def __enter__(self) -> "SeleniumISUScheduleClient":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def driver(self) -> webdriver.Chrome:
        if self._driver is None:
            raise RuntimeError("Selenium driver is not started")
        return self._driver

    def _wait(self, seconds: Optional[int] = None) -> WebDriverWait:
        return WebDriverWait(self.driver, seconds or self.options.wait_seconds)

    def start(self) -> None:
        if self._driver is not None:
            return

        chrome_options = webdriver.ChromeOptions()
        if self.options.headless:
            chrome_options.add_argument("--headless=new")
        chrome_options.add_argument("--window-size=1400,900")
        chrome_options.add_argument("--disable-gpu")

        if self.options.profile_dir:
            profile_path = self.options.profile_dir.resolve()
            profile_path.mkdir(parents=True, exist_ok=True)
            chrome_options.add_argument(f"--user-data-dir={profile_path}")

        self._driver = webdriver.Chrome(options=chrome_options)
        self.driver.get(self.options.url)

        if self.options.manual_login:
            print(
                "\n[selenium] Открыл страницу ИСУ. Авторизуйся в окне Chrome вручную.\n"
                "[selenium] Когда увидишь форму расписания (кнопка 'Найти'), вернись сюда и нажми Enter...\n"
            )
            input()

        # Дождаться появления формы (это и есть сигнал, что мы на нужной странице)
        self._wait().until(EC.presence_of_element_located((By.ID, "wwvFlowForm")))

    def close(self) -> None:
        if self._driver is None:
            return
        try:
            self._driver.quit()
        finally:
            self._driver = None

    def _click_first(self, selectors: list[tuple[str, str]], timeout: int = 15) -> None:
        last_err: Optional[Exception] = None
        for by, sel in selectors:
            try:
                el = self._wait(timeout).until(EC.element_to_be_clickable((by, sel)))
                try:
                    el.click()
                except ElementClickInterceptedException:
                    # Иногда select2 оставляет маску поверх страницы.
                    # JS-click обычно проходит даже при перекрытии.
                    self.driver.execute_script("arguments[0].click();", el)
                return
            except Exception as e:
                last_err = e
        raise last_err or RuntimeError("No selectors matched")

    def _send_keys_first(self, selectors: list[tuple[str, str]], keys: str, timeout: int = 15) -> None:
        last_err: Optional[Exception] = None
        for by, sel in selectors:
            try:
                el = self._wait(timeout).until(EC.visibility_of_element_located((by, sel)))
                el.clear()
                el.send_keys(keys)
                return
            except Exception as e:
                last_err = e
        raise last_err or RuntimeError("No input selectors matched")

    def _ensure_auditory_mode(self) -> None:
        try:
            sel = Select(self.driver.find_element(By.ID, "SCH_TYPE"))
            sel.select_by_value("3")
        except Exception:
            return

    def _select2_choose(self, query: str) -> None:
        # Очистить предыдущие выбранные значения (select2 multi)
        try:
            for close_btn in self.driver.find_elements(By.CSS_SELECTOR, "#s2id_SCH_ID2 a.select2-search-choice-close"):
                try:
                    close_btn.click()
                except Exception:
                    continue
        except Exception:
            pass

        # 1) Открыть dropdown
        self._click_first(
            selectors=[
                (By.CSS_SELECTOR, "#s2id_SCH_ID2"),  # select2 v3 container
                (By.XPATH, "//label[@for='SCH_ID2']/following::*[contains(@class,'select2')][1]"),
                (By.CSS_SELECTOR, "span.select2-container"),
            ],
            timeout=20,
        )

        # 2) Ввести текст поиска.
        # У select2 часто есть гонка: `select2-no-results` может появиться на мгновение
        # до прихода AJAX-ответа. Поэтому no-results нельзя трактовать как окончательный результат сразу.
        input_el = None
        last_err: Optional[Exception] = None
        for by, sel in [
            (By.CSS_SELECTOR, "input.select2-input"),
            (By.CSS_SELECTOR, "input.select2-search__field"),
            (By.XPATH, "//input[contains(@class,'select2-input')]"),
            (By.XPATH, "//input[contains(@class,'select2-search__field')]"),
        ]:
            try:
                input_el = self._wait(20).until(EC.visibility_of_element_located((by, sel)))
                break
            except Exception as e:
                last_err = e

        if input_el is None:
            raise RuntimeError("Select2 search input not found after opening dropdown") from last_err

        try:
            input_el.click()
        except Exception:
            pass

        # Надёжная очистка (clear() в select2 иногда не работает)
        try:
            input_el.send_keys(Keys.COMMAND, "a")
            input_el.send_keys(Keys.BACKSPACE)
        except Exception:
            try:
                input_el.send_keys(Keys.CONTROL, "a")
                input_el.send_keys(Keys.BACKSPACE)
            except Exception:
                try:
                    input_el.clear()
                except Exception:
                    pass

        input_el.send_keys(query)

        # Подождать чтобы фильтр обработал запрос
        time.sleep(2)

        # 3) Дождаться появления результатов и выбрать подходящий
        try:
            self._wait(20).until(
                EC.any_of(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "li.select2-result-selectable")),
                    EC.presence_of_element_located((By.CSS_SELECTOR, "li.select2-no-results")),
                )
            )
        except TimeoutException as e:
            raise RuntimeError("Select2 did not show results in time") from e

        def _visible_selectables(drv) -> int:
            try:
                return sum(
                    1
                    for el in drv.find_elements(By.CSS_SELECTOR, "li.select2-result-selectable")
                    if el.is_displayed()
                )
            except Exception:
                return 0

        def _no_results_visible(drv) -> bool:
            try:
                return any(el.is_displayed() for el in drv.find_elements(By.CSS_SELECTOR, "li.select2-no-results"))
            except Exception:
                return False

        if _no_results_visible(self.driver) and _visible_selectables(self.driver) == 0:
            # даём шанс AJAX-результатам прийти
            try:
                self._wait(3).until(lambda d: _visible_selectables(d) > 0)
            except TimeoutException:
                current_url = ""
                try:
                    current_url = self.driver.current_url
                except Exception:
                    current_url = ""
                raise RuntimeError(
                    f"Nothing found in select2 for query: {query}. (url={current_url or 'unknown'})"
                )

        # Пытаемся кликнуть по результату, который содержит введённую строку
        candidates = [
            el
            for el in self.driver.find_elements(By.CSS_SELECTOR, "li.select2-result-selectable")
            if getattr(el, "is_displayed", lambda: True)()
        ]
        if not candidates:
            raise RuntimeError(f"No selectable results in select2 for query: {query}")

        chosen = None
        q = query.strip()
        for el in candidates:
            try:
                if q and q in el.text:
                    chosen = el
                    break
            except Exception:
                continue
        if chosen is None:
            chosen = candidates[0]

        self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", chosen)
        try:
            chosen.click()
        except ElementClickInterceptedException:
            self.driver.execute_script("arguments[0].click();", chosen)

        # 4) Убедиться, что hidden input реально заполнен (p_v33)
        def _has_value(drv) -> bool:
            try:
                v = drv.find_element(By.ID, "SCH_ID2").get_attribute("value")
                return bool(v and v.strip())
            except Exception:
                return False

        if not self._wait(20).until(lambda d: _has_value(d)):
            raise RuntimeError("Select2 selection did not populate SCH_ID2 value")

    def _close_select2_if_open(self) -> None:
        # После выбора select2 иногда остаётся маска, которая перехватывает клики.
        try:
            mask = self.driver.find_element(By.ID, "select2-drop-mask")
            if mask.is_displayed():
                # ESC обычно закрывает dropdown.
                self.driver.switch_to.active_element.send_keys(Keys.ESCAPE)
                self._wait(10).until(EC.invisibility_of_element_located((By.ID, "select2-drop-mask")))
        except NoSuchElementException:
            return
        except TimeoutException:
            # Попробуем кликнуть в пустое место.
            try:
                self.driver.find_element(By.TAG_NAME, "body").click()
            except Exception:
                pass

    def fetch_schedule_html(self, auditory: str) -> str:
        # Убедиться что форма есть
        self._wait().until(EC.presence_of_element_located((By.ID, "wwvFlowForm")))
        self._ensure_auditory_mode()
        self._select2_choose(auditory)
        self._close_select2_if_open()

        # Нажать "Найти"
        self._click_first(
            selectors=[
                (By.XPATH, "//form[@id='wwvFlowForm']//button[contains(., 'Найти')]"),
                (By.XPATH, "//button[contains(., 'Найти')]"),
            ],
            timeout=20,
        )

        # Дождаться результата: таблица отчёта или строки
        try:
            self._wait().until(
                EC.any_of(
                    EC.presence_of_element_located((By.ID, "report_AUDITORY")),
                    EC.presence_of_element_located((By.CSS_SELECTOR, "tr.report_column")),
                )
            )
        except TimeoutException:
            pass

        return self.driver.page_source

    def fetch_schedule_html_batch(self, auditories: List[str], num_tabs: int = 5) -> List[Dict[str, str]]:
        """Обработать множество аудиторий параллельно через несколько вкладок."""
        results: List[Dict[str, str]] = []
        
        # Открыть дополнительные вкладки
        for _ in range(num_tabs - 1):
            self.driver.execute_script("window.open('');")
        
        # Получить список всех окон и загрузить страницу в каждой
        windows = self.driver.window_handles
        for window in windows[1:]:  # [1:] потому что первая уже загружена
            self.driver.switch_to.window(window)
            self.driver.get(self.options.url)
            self._wait().until(EC.presence_of_element_located((By.ID, "wwvFlowForm")))
        
        # Распределить аудитории по вкладкам и обработать их
        for i, auditory in enumerate(auditories):
            tab_index = i % len(windows)
            self.driver.switch_to.window(windows[tab_index])
            
            try:
                # Убедиться что форма есть
                self._wait().until(EC.presence_of_element_located((By.ID, "wwvFlowForm")))
                self._ensure_auditory_mode()
                self._select2_choose(auditory)
                self._close_select2_if_open()

                # Нажать "Найти"
                self._click_first(
                    selectors=[
                        (By.XPATH, "//form[@id='wwvFlowForm']//button[contains(., 'Найти')]"),
                        (By.XPATH, "//button[contains(., 'Найти')]"),
                    ],
                    timeout=20,
                )

                # Дождаться результата
                try:
                    self._wait().until(
                        EC.any_of(
                            EC.presence_of_element_located((By.ID, "report_AUDITORY")),
                            EC.presence_of_element_located((By.CSS_SELECTOR, "tr.report_column")),
                        )
                    )
                except TimeoutException:
                    pass

                html = self.driver.page_source
                results.append({"id": auditory, "html": html})
            except Exception as e:
                results.append({"id": auditory, "html": "", "error": str(e)})
        
        return results
