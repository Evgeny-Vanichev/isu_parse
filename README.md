# ISU parser (аудитории → свободные окна)

Проект ищет свободные интервалы в аудиториях по расписанию ИСУ. Пока что единственный обнаруженный стабильный способ получения HTML — через Selenium (реальный браузер).

Актуально тем, кому лень вбивать номера всех интересующий аудиторий руками. 

## Установка
склонировать репозиторий

```bash
python3 -m venv .venv
source .venv/bin/activate # в зависимости оболочки вашего терминала
pip install -r requirements.txt
```

Нужен установленный Google Chrome (или Chromium).

## Входные файлы

- `classrooms.txt` — список аудиторий (по одной на строку):
  - `2138, vk`
  - `2137, сотка`
  - `2306/2, alfa` (ID с `/` поддерживается)
- `time.txt` — диапазон времени: `09:00 18:00`

## CLI запуск

По умолчанию читает `classrooms.txt` и `time.txt`.

Selenium (рекомендуется):
```bash
python main.py --date 07.03.2026
```

Полезные опции:
```bash
python main.py --date 07.03.2026 --headless
python main.py --profile-dir .chrome_profile
python main.py --no-manual-login
```

Примечания:
- При первом запуске без `--no-manual-login` откроется Chrome — залогиньтесь в ИСУ, чтобы куки сохранились в `.chrome_profile`.
- HTML ответов можно сохранять в кэш (для отладки): `--html-cache html_cache` (по умолчанию так и стоит).

## GUI (Streamlit)

```bash
streamlit run ui_app.py
```

Откройте URL из вывода (обычно http://localhost:8501) и нажмите «Проверить».

## Отладка

- Папка `html_cache/` используется как кэш HTML и обычно не коммитится (см. `.gitignore`).
