import io
import os
import re
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import plotly.express as px
import streamlit as st

from selenium_client import SeleniumClientOptions, SeleniumISUScheduleClient
from main import find_free_intervals, parse_lesson_times


MIN_FREE_INTERVAL_TO_SHOW_MINUTES = 30


@dataclass
class Classroom:
    id: str
    name: str


def _safe_filename_component(value: str) -> str:
    """Make a safe filename component out of arbitrary input.

    In particular, prevents ids like "2306/2" from being treated as folders.
    """
    value = value.strip()
    if not value:
        return "unknown"
    # Normalize common path separators first
    value = value.replace("/", "-").replace("\\", "-")
    # Replace OS-specific separators defensively
    value = value.replace(os.sep, "-")
    if os.altsep:
        value = value.replace(os.altsep, "-")
    # Replace anything suspicious with underscore
    value = re.sub(r"[^0-9A-Za-zА-Яа-я._-]+", "_", value)
    return value[:200]


def _parse_time_hhmm(value: str) -> Tuple[int, int]:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError("Expected HH:MM")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("Invalid time")
    return h, m


def _time_to_minutes(value: str) -> int:
    h, m = _parse_time_hhmm(value)
    return h * 60 + m


def _minutes_to_hhmm(minutes: int) -> str:
    h = minutes // 60
    m = minutes % 60
    return f"{h:02d}:{m:02d}"


def _read_classrooms_text(text: str) -> List[Classroom]:
    classrooms: List[Classroom] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "," in line:
            aud_id, aud_name = line.split(",", 1)
        elif " " in line:
            aud_id, aud_name = line.split(" ", 1)
        else:
            aud_id, aud_name = line, f"Аудитория {line}"
        classrooms.append(Classroom(id=aud_id.strip(), name=aud_name.strip()))
    return classrooms


def _read_classrooms_uploaded(uploaded) -> List[Classroom]:
    raw = uploaded.getvalue()
    text = raw.decode("utf-8", errors="replace")
    return _read_classrooms_text(text)


def _compute_free_intervals_for_classroom(
    *,
    classroom: Classroom,
    date_str: str,
    start_time: str,
    end_time: str,
    selenium_client: SeleniumISUScheduleClient,
    html_cache_dir: Optional[Path],
) -> Optional[List[Dict]]:
    cache_path: Optional[Path] = None
    if html_cache_dir is not None:
        html_cache_dir.mkdir(parents=True, exist_ok=True)
        safe_id = _safe_filename_component(classroom.id)
        cache_path = html_cache_dir / f"schedule_{safe_id}.html"

    try:
        html = selenium_client.fetch_schedule_html(classroom.id)
    except Exception:
        # Fallback: if Selenium failed (e.g. select2 found nothing), try cached HTML.
        if cache_path is not None and cache_path.exists():
            html = cache_path.read_text(encoding="utf-8", errors="replace")
        else:
            raise

    if cache_path is not None:
        cache_path.write_text(html, encoding="utf-8")

    lessons = parse_lesson_times(html, date=date_str)
    if lessons is None:
        return None

    free_intervals = find_free_intervals(lessons, start_time, end_time)
    return free_intervals


def _build_timeline_rows(
    *,
    classrooms: List[Classroom],
    free_by_id: Dict[str, List[Dict]],
    base_date: date_type,
) -> List[Dict]:
    rows: List[Dict] = []
    for classroom in classrooms:
        intervals = free_by_id.get(classroom.id, [])
        for interval in intervals:
            # Skip short gaps (typically breaks)
            if int(interval.get("duration", 0)) <= MIN_FREE_INTERVAL_TO_SHOW_MINUTES:
                continue
            start_min = _time_to_minutes(interval["start"])
            end_min = _time_to_minutes(interval["end"])
            start_dt = datetime.combine(base_date, datetime.min.time()).replace(
                hour=start_min // 60, minute=start_min % 60
            )
            end_dt = datetime.combine(base_date, datetime.min.time()).replace(
                hour=end_min // 60, minute=end_min % 60
            )
            rows.append(
                {
                    "auditory": f"{classroom.name} ({classroom.id})",
                    "start": start_dt,
                    "end": end_dt,
                    "duration_min": interval.get("duration", end_min - start_min),
                }
            )
    return rows


def _max_interval_minutes(intervals: List[Dict]) -> int:
    max_minutes = 0
    for interval in intervals:
        try:
            minutes = int(interval.get("duration", 0))
        except Exception:
            minutes = 0
        max_minutes = max(max_minutes, minutes)
    return max_minutes


def main() -> None:
    st.set_page_config(page_title="ISU Auditory Free Slots", layout="wide")
    st.title("Поиск свободных окон аудиторий (ИСУ)")

    with st.sidebar:
        st.header("Параметры")

        chosen_date = st.date_input("Дата", value=datetime.now().date())
        start_time = st.text_input("Начало (HH:MM)", value="09:00")
        end_time = st.text_input("Конец (HH:MM)", value="18:00")

        st.divider()
        st.subheader("Список аудиторий")
        uploaded = st.file_uploader("Загрузить classrooms.txt", type=["txt", "csv"])
        default_text = ""
        try:
            default_text = Path("classrooms.txt").read_text(encoding="utf-8")
        except FileNotFoundError:
            default_text = ""
        classrooms_text = st.text_area(
            "...или вставить текст", value=default_text, height=180
        )

        st.divider()
        st.subheader("Selenium")
        selenium_url = st.text_input(
            "Start URL",
            value="https://isu.ifmo.ru/pls/apex/f?p=2143:15",
        )
        profile_dir = st.text_input(
            "Chrome profile dir (cookies)", value=".chrome_profile"
        )
        headless = st.checkbox("Headless", value=False)
        no_manual_login = st.checkbox(
            "Не спрашивать ручной логин (нужны куки)", value=True
        )
        html_cache_dir = st.text_input("HTML cache dir", value="html_cache")
        num_tabs = st.number_input("Количество параллельных вкладок", min_value=1, max_value=15, value=5)

        run_btn = st.button("Проверить", type="primary")

    # Validate time
    try:
        _ = _parse_time_hhmm(start_time)
        _ = _parse_time_hhmm(end_time)
        if _time_to_minutes(start_time) >= _time_to_minutes(end_time):
            st.error("Начало должно быть меньше конца")
            return
    except Exception:
        st.error("Неверный формат времени. Нужно HH:MM")
        return

    # Read classrooms
    classrooms: List[Classroom] = []
    if uploaded is not None:
        classrooms = _read_classrooms_uploaded(uploaded)
    else:
        classrooms = _read_classrooms_text(classrooms_text)

    if not classrooms:
        st.warning("Нет аудиторий. Загрузите файл или вставьте список.")
        return

    st.caption(f"Аудиторий в списке: {len(classrooms)}")

    if not run_btn:
        st.info("Задай параметры и нажми ‘Проверить’.")
        return

    date_str = chosen_date.strftime("%d.%m.%Y")

    selenium_options = SeleniumClientOptions(
        url=selenium_url,
        headless=headless,
        manual_login=not no_manual_login,
        profile_dir=None if not profile_dir else Path(profile_dir),
    )

    cache_dir_path: Optional[Path] = None
    if html_cache_dir.strip():
        cache_dir_path = Path(html_cache_dir)

    free_by_id: Dict[str, List[Dict]] = {}
    failed_parse: List[Classroom] = []
    failed_cache_write: List[Classroom] = []
    fetch_errors: List[Tuple[Classroom, str]] = []

    # Подготовить список всех аудиторий для параллельной обработки
    client = SeleniumISUScheduleClient(selenium_options)
    try:
        client.start()

        # Обработать аудитории параллельно через несколько вкладок
        results = client.fetch_schedule_html_batch(
            auditories=[c.id for c in classrooms],
            num_tabs=num_tabs,
        )
        
        # Распределить результаты по classroom объектам
        results_by_id = {result["id"]: result for result in results}
        
        progress = st.progress(0)
        status = st.empty()
        
        for idx, classroom in enumerate(classrooms, start=1):
            status.write(f"Обрабатываю {classroom.name} ({classroom.id})…")

            try:
                # Получить HTML из результатов batch обработки
                result = results_by_id.get(classroom.id, {})
                html = result.get("html", "")
                
                if not html:
                    raise Exception(f"HTML не получен для {classroom.id}")
                
                # Сохранить в кеш если нужно
                cache_path: Optional[Path] = None
                if cache_dir_path is not None:
                    cache_dir_path.mkdir(parents=True, exist_ok=True)
                    safe_id = _safe_filename_component(classroom.id)
                    cache_path = cache_dir_path / f"schedule_{safe_id}.html"
                    cache_path.write_text(html, encoding="utf-8")
                
                # Распарсить расписание
                lessons = parse_lesson_times(html, date=date_str)
                if lessons is None:
                    raise Exception(f"Не удалось распарсить расписание для {classroom.id}")
                
                free_intervals = find_free_intervals(lessons, start_time, end_time)
                if free_intervals is not None:
                    free_by_id[classroom.id] = free_intervals
                else:
                    failed_parse.append(classroom)
                    
            except OSError:
                # Cache write failure or other filesystem issue
                failed_cache_write.append(classroom)
            except Exception as e:
                fetch_errors.append((classroom, str(e)))

            progress.progress(idx / len(classrooms))

    finally:
        client.close()

    if failed_cache_write:
        st.warning(
            "Не удалось сохранить HTML в кеш для: "
            + ", ".join(f"{c.id}" for c in failed_cache_write)
            + ". Продолжаю без кеша для них."
        )

    if failed_parse:
        st.warning(
            "Не удалось получить/распарсить расписание для: "
            + ", ".join(f"{c.id}" for c in failed_parse)
            + (". Проверь HTML в кеше." if cache_dir_path else ".")
        )

    if fetch_errors:
        with st.expander("Ошибки Selenium (подробно)"):
            for classroom, err in fetch_errors:
                st.write(f"{classroom.id} — {err}")

    # Filter: show only classrooms that have at least one continuous free interval > 30 minutes.
    visible_classrooms = [
        c
        for c in classrooms
        if _max_interval_minutes(free_by_id.get(c.id, [])) > MIN_FREE_INTERVAL_TO_SHOW_MINUTES
    ]
    hidden_count = len(classrooms) - len(visible_classrooms)
    if hidden_count > 0:
        st.caption(
            f"Скрыто аудиторий без свободных окон > {MIN_FREE_INTERVAL_TO_SHOW_MINUTES} мин: {hidden_count}"
        )

    timeline_rows = _build_timeline_rows(
        classrooms=visible_classrooms, free_by_id=free_by_id, base_date=chosen_date
    )

    if not timeline_rows:
        st.error("Свободных окон не найдено (или не удалось распарсить HTML).")
        return

    df = timeline_rows
    fig = px.timeline(
        df,
        x_start="start",
        x_end="end",
        y="auditory",
        color="auditory",
        hover_data={"duration_min": True, "start": True, "end": True},
    )

    # Keep bars compact: set figure height proportional to number of rows.
    # This prevents overly thick bars when there are few classrooms.
    row_height_px = 26
    base_padding_px = 180
    fig_height = row_height_px * max(1, len(visible_classrooms)) + base_padding_px
    fig_height = max(320, min(900, fig_height))

    fig.update_layout(showlegend=False, height=fig_height, margin=dict(l=10, r=10, t=10, b=10))
    fig.update_yaxes(autorange="reversed")

    st.subheader("Таймлайн свободного времени")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Таблица окон")
    # Render a compact table
    table_rows: List[Dict] = []
    for classroom in visible_classrooms:
        for interval in free_by_id.get(classroom.id, []):
            if int(interval.get("duration", 0)) <= MIN_FREE_INTERVAL_TO_SHOW_MINUTES:
                continue
            table_rows.append(
                {
                    "id": classroom.id,
                    "name": classroom.name,
                    "start": interval["start"],
                    "end": interval["end"],
                    "duration_min": interval["duration"],
                }
            )
    st.dataframe(table_rows, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
