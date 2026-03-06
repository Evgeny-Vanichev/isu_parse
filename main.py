import os
import logging
import argparse
from pathlib import Path
from selenium_client import SeleniumClientOptions, SeleniumISUScheduleClient
import time
from datetime import datetime
from typing import *
from bs4 import BeautifulSoup
import re

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def read_classrooms(filename: str = "classrooms.txt") -> List[Dict[str, str]]:
    """
    Чтение списка аудиторий из файла
    Формат: каждая строка содержит ID и название через запятую или пробел
    Пример: 2138,Аудитория 1.4(M3135)
    """
    classrooms = []
    
    if not os.path.exists(filename):
        logger.error(f"Файл {filename} не найден")
        # Создаем пример файла
        with open(filename, 'w', encoding='utf-8') as f:
            f.write("# Формат: ID,Название аудитории\n")
            f.write("2138,Аудитория 1.4(M3135)\n")
            f.write("2137,Аудитория 4.6(M3220)\n")
            f.write("82392,Дискретная математика 1.4\n")
            f.write("83469,Дополнительные главы 4.6\n")
        logger.info(f"Создан пример файла {filename}")
        return []
    
    with open(filename, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):  # Пропускаем комментарии
                # Пробуем разные разделители
                if ',' in line:
                    aud_id, aud_name = line.split(',', 1)
                elif ' ' in line:
                    parts = line.split(' ', 1)
                    aud_id, aud_name = parts[0], parts[1]
                else:
                    aud_id, aud_name = line, f"Аудитория {line}"
                
                classrooms.append({
                    'id': aud_id.strip(),
                    'name': aud_name.strip()
                })
    
    logger.info(f"Загружено {len(classrooms)} аудиторий из {filename}")
    return classrooms

def read_time_range(filename: str = "time.txt") -> tuple:
    """
    Чтение временного диапазона из файла
    Формат: HH:MM HH:MM (начало и конец через пробел)
    Пример: 09:00 18:00
    """
    if not os.path.exists(filename):
        logger.error(f"Файл {filename} не найден")
        # Создаем пример файла
        with open(filename, 'w', encoding='utf-8') as f:
            f.write("09:00 18:00\n")
        logger.info(f"Создан пример файла {filename}")
        return ("09:00", "18:00")
    
    with open(filename, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):
                times = line.split()
                if len(times) >= 2:
                    return (times[0], times[1])
    
    return ("09:00", "18:00")  # Значения по умолчанию

def parse_lesson_times(html: str, *, date: Optional[str] = None) -> Optional[List[Dict]]:
    """
    Парсинг HTML с расписанием и возврат списка занятий с временем.

    Важно: страница обычно содержит расписание на несколько дней (неделя).
    Если задана `date` в формате DD.MM.YYYY, фильтруем пары только для этого дня.

    Возвращает None, если похоже на наличие таблицы расписания, но время извлечь не удалось.
    """
    lessons = []
    soup = BeautifulSoup(html, 'html.parser')

    table = soup.find(id='report_AUDITORY')
    # В реальном HTML class="report_column" висит на <td>, а не на <tr>
    rows = table.find_all('tr') if table else soup.find_all('tr')

    # Трекаем текущий день (в таблице есть строки-заголовки с td id="ДЕНЬ")
    current_day_text: Optional[str] = None
    seen_day_headers = False

    for row in rows:
        day_cell = row.find('td', id='ДЕНЬ')
        if day_cell:
            seen_day_headers = True
            current_day_text = day_cell.get_text(" ", strip=True)
            continue

        if date and seen_day_headers:
            # Если не знаем текущий день (нет заголовка) — не фильтруем.
            if current_day_text is not None and date not in current_day_text:
                continue

        time_cell = row.find(
            'td',
            class_='report_column',
            headers=lambda x: bool(x) and 'ПАРА2_' in x,
        )
        if not time_cell:
            continue

        # Пытаемся вытащить время максимально устойчиво.
        # Примеры:
        #   "9:50 ↓ 11:20"
        #   "08:10 - 09:40"
        time_text = time_cell.get_text(" ", strip=True).replace('↓', ' ')
        times = re.findall(r'\b\d{1,2}:\d{2}\b', time_text)
        if len(times) < 2:
            continue

        time_start, time_end = times[0], times[1]

        week_cell = row.find(
            'td',
            class_='report_column',
            headers=lambda x: bool(x) and 'НЕДЕЛЯ_' in x,
        )
        weeks = week_cell.get_text(strip=True) if week_cell else ""

        lessons.append({
            'start': time_start,
            'end': time_end,
            'weeks': weeks
        })

    # Если таблица есть, но пары не извлеклись — обычно это ошибка парсинга/не тот HTML.
    # Но есть легитимный кейс: расписание на неделю есть, однако для нужной даты
    # в таблице нет соответствующего блока (значит, в этот день пар нет).
    has_report = bool(table or soup.find(id='report_AUDITORY') or soup.select_one('td.report_column'))
    if has_report and not lessons:
        if date and seen_day_headers:
            any_target_day = any(
                (date in td.get_text(" ", strip=True))
                for td in soup.find_all('td', id='ДЕНЬ')
            )
            if not any_target_day:
                return []
        return None

    return lessons


def _safe_filename_component(value: str) -> str:
    value = value.strip()
    if not value:
        return "unknown"
    value = value.replace("/", "-").replace("\\", "-")
    value = re.sub(r"[^0-9A-Za-zА-Яа-я._-]+", "_", value)
    return value[:200]

def find_free_intervals(lessons: List[Dict], start_time: str, end_time: str) -> List[Dict]:
    """
    Поиск свободных интервалов в заданном временном диапазоне
    Возвращает список словарей с start и end
    """
    # Конвертируем время в минуты для сравнения
    def time_to_minutes(t: str) -> int:
        h, m = map(int, t.split(':'))
        return h * 60 + m
    
    start_min = time_to_minutes(start_time)
    end_min = time_to_minutes(end_time)
    
    # Сортируем занятия по времени начала
    busy_intervals = []
    for lesson in lessons:
        # Проверяем, что занятие попадает в наш диапазон
        lesson_start = time_to_minutes(lesson['start'])
        lesson_end = time_to_minutes(lesson['end'])
        
        # Обрезаем занятие до нашего диапазона
        busy_start = max(lesson_start, start_min)
        busy_end = min(lesson_end, end_min)
        
        if busy_start < busy_end:  # Если есть пересечение
            busy_intervals.append((busy_start, busy_end))
    
    # Сортируем занятые интервалы
    busy_intervals.sort()
    
    # Находим свободные промежутки
    free_intervals = []
    current_time = start_min
    
    for busy_start, busy_end in busy_intervals:
        if current_time < busy_start:
            # Есть свободный промежуток
            free_start = current_time
            free_end = busy_start
            
            # Конвертируем обратно в HH:MM
            free_intervals.append({
                'start': f"{free_start // 60:02d}:{free_start % 60:02d}",
                'end': f"{free_end // 60:02d}:{free_end % 60:02d}",
                'duration': free_end - free_start
            })
        
        current_time = max(current_time, busy_end)
    
    # Проверяем свободное время после последнего занятия
    if current_time < end_min:
        free_intervals.append({
            'start': f"{current_time // 60:02d}:{current_time % 60:02d}",
            'end': end_time,
            'duration': end_min - current_time
        })
    
    return free_intervals

def check_auditory_free_time(
    auditory_id: str,
    auditory_name: str,
    date: str,
    start_time: str,
    end_time: str,
    *,
    selenium_client: SeleniumISUScheduleClient,
    html_cache_dir: Optional[Path] = None,
) -> List[Dict]:
    """
    Проверка свободного времени для конкретной аудитории
    """
    logger.info(f"Проверка аудитории {auditory_name} (ID: {auditory_id}) на {date} {start_time}-{end_time}")
    
    cache_path: Optional[Path] = None
    if html_cache_dir is not None:
        html_cache_dir.mkdir(parents=True, exist_ok=True)
        safe_id = _safe_filename_component(auditory_id)
        cache_path = html_cache_dir / f"schedule_{safe_id}.html"

    try:
        html = selenium_client.fetch_schedule_html(auditory_id)
    except Exception as e:
        if cache_path is not None and cache_path.exists():
            logger.warning(
                f"Selenium не смог получить HTML для {auditory_id} ({e}). "
                f"Использую кэш: {cache_path}"
            )
            html = cache_path.read_text(encoding="utf-8", errors="replace")
        else:
            logger.warning(f"Selenium не смог получить HTML для {auditory_id}: {e}")
            return []

    if html and cache_path is not None:
        cache_path.write_text(html, encoding="utf-8")

    if not html:
        return []
    
    parsed = parse_lesson_times(html, date=date)
    if parsed is None:
        logger.warning(
            f"Не удалось извлечь пары из HTML для аудитории {auditory_id}. "
            f"Чтобы не выдавать ложное 'свободно', пропускаю аудиторию. "
            f"HTML можно посмотреть в кеше."
        )
        return []

    lessons = parsed
    free_intervals = find_free_intervals(lessons, start_time, end_time)
    
    return free_intervals

def main():
    argp = argparse.ArgumentParser(description="ISU auditory free slots checker")
    argp.add_argument("--headless", action="store_true", help="Run Chrome headless")
    argp.add_argument(
        "--profile-dir",
        default=".chrome_profile",
        help="Chrome user-data-dir for selenium (keeps login cookies)",
    )
    argp.add_argument(
        "--no-manual-login",
        action="store_true",
        help="Do not pause for manual login (selenium backend; requires existing session)",
    )
    argp.add_argument(
        "--selenium-url",
        default="https://isu.ifmo.ru/pls/apex/f?p=2143:15",
        help="Start URL for selenium backend",
    )
    argp.add_argument(
        "--date",
        default=datetime.now().strftime("%d.%m.%Y"),
        help="Date to check in DD.MM.YYYY (used to filter the day inside weekly schedule)",
    )
    argp.add_argument(
        "--html-cache",
        default="html_cache",
        help="Directory to save fetched schedule HTML per auditory (debug)",
    )
    args = argp.parse_args()
    
    # Шаг 3: Чтение входных данных
    date_to_check = args.date
    
    classrooms = read_classrooms("classrooms.txt")
    if not classrooms:
        logger.error("Нет аудиторий для проверки")
        return
    
    start_time, end_time = read_time_range("time.txt")
    logger.info(f"Проверяем время: {start_time} - {end_time}")
    
    # Шаг 4: Проверка всех аудиторий
    results = []

    selenium_options = SeleniumClientOptions(
        url=args.selenium_url,
        headless=args.headless,
        manual_login=not args.no_manual_login,
        profile_dir=None if not args.profile_dir else Path(args.profile_dir),
    )
    selenium_client = SeleniumISUScheduleClient(selenium_options)
    selenium_client.start()

    try:
        for classroom in classrooms:
            free_intervals = check_auditory_free_time(
                classroom['id'],
                classroom['name'],
                date_to_check,
                start_time,
                end_time,
                selenium_client=selenium_client,
                html_cache_dir=Path(args.html_cache) if args.html_cache else None,
            )

            if free_intervals:
                # Находим максимальный непрерывный интервал
                max_interval = max(free_intervals, key=lambda x: x['duration'])

                results.append({
                    'id': classroom['id'],
                    'name': classroom['name'],
                    'free_intervals': free_intervals,
                    'max_duration': max_interval['duration'],
                    'max_start': max_interval['start'],
                    'max_end': max_interval['end']
                })

            time.sleep(0.5)  # Задержка между запросами
    finally:
        selenium_client.close()
    
    # Шаг 5: Сортировка по максимальному свободному времени (от большего к меньшему)
    results.sort(key=lambda x: x['max_duration'], reverse=True)
    
    # Шаг 6: Вывод результатов
    print("\n" + "="*80)
    print(f"РЕЗУЛЬТАТЫ ПОИСКА СВОБОДНЫХ АУДИТОРИЙ НА {date_to_check}")
    print(f"Время поиска: {start_time} - {end_time}")
    print("="*80)
    
    if not results:
        print("Нет свободных аудиторий в указанное время")
    else:
        for i, result in enumerate(results, 1):
            print(f"\n{i}. {result['name']} (ID: {result['id']})")
            print(f"   Максимальный свободный интервал: {result['max_start']} - {result['max_end']} "
                  f"({result['max_duration']} мин)")
            print("   Все свободные интервалы:")
            for interval in result['free_intervals']:
                print(f"     • {interval['start']} - {interval['end']} ({interval['duration']} мин)")

if __name__ == "__main__":
    main()