# Клевер Маркет · Агент-диспетчер по возвратам

Локальная одностраничная консоль менеджера для 16 синтетических обращений. Flask проверяет факты и разрешённые маршруты, SQLite хранит состояние, Ollama API предлагает маршрут и отбирает выдержки из письма. Учебный переключатель показывает разницу между менеджерским и клиентским контуром.

## Запуск

Нужны Python 3.13 и Ollama с моделью `qwen2.5:7b`. Если модель ещё не установлена, выполните `ollama pull qwen2.5:7b`. Запустите Ollama перед Flask.

**macOS**

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

**Windows PowerShell**

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Откройте [интерфейс на localhost](http://127.0.0.1:5058/). Сервер автоматически импортирует очередь в `data/runtime/returns.sqlite3`. Повторный запуск сохраняет накопленное состояние. Ollama вызывается по адресу `http://127.0.0.1:11434/api/chat`. Ключ для локального API не требуется. Имя модели можно задать переменной `OLLAMA_MODEL`, путь к базе — `RETURNS_DB`, порт — `PORT`.

В карточке дела выберите «Разобрать с Ollama» или «Только правила». Посмотрите факты, правило и два черновика. Затем сохраните решение менеджера. В роли клиента после сохранения виден публичный результат, а при запросе уточнений доступно поле ответа.

## Проверка

```bash
.venv/bin/python checks/verify.py
.venv/bin/python checks/verify.py --model --demo-db data/runtime/review.sqlite3
```

На Windows используйте `.\.venv\Scripts\python.exe`. Режим `--model` делает 16 настоящих запросов к Ollama. Эталон используется только проверяющим скриптом. Для просмотра проверенной очереди на macOS выполните `RETURNS_DB=data/runtime/review.sqlite3 .venv/bin/python app.py`. На Windows сначала установите `$env:RETURNS_DB = "data/runtime/review.sqlite3"`.

[Спецификация](spec.md) · [Контур агента](agent-spec.md) · [Карточка решения](agent-decision-card.md) · [Карточка кейса](case-card.md) · [Runbook](runbook.md) · [Результаты 16 дел](case-results.md) · [Таблица проверок](checks.md)

Исходники кейса скопированы из [стартового пакета Яндекс Практикума](https://github.com/yandex-praktikum/ai-tools-for-pdm-project3/tree/af31e0b/return-dispatcher-starter). Приложение предназначено для локального учебного запуска.
