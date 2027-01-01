# Project Tracker 2.0 · Win+macOS

Настольное приложение для управления проектами и задачами в небольшой команде. Данные хранятся на компьютере пользователя. В новом профиле нет проектов, демонстрационных данных и сохранённых входов.

## Скачать

| Платформа | Основная загрузка | Переносимый архив | Установка и суммы SHA-256 |
| --- | --- | --- | --- |
| Windows x64 · Intel и AMD | [EXE](https://github.com/vasyadiagnost/project-tracker-2.0/releases/download/v2.0.0-dev.1-windows/ProjectTracker-Setup-x64.exe) | [ZIP](https://github.com/vasyadiagnost/project-tracker-2.0/releases/download/v2.0.0-dev.1-windows/ProjectTracker-2.0.0.dev1-windows-x64.zip) | [Выпуск для Windows](https://github.com/vasyadiagnost/project-tracker-2.0/releases/tag/v2.0.0-dev.1-windows) |
| macOS · Apple Silicon | [DMG](https://github.com/vasyadiagnost/project-tracker-2.0/releases/download/v2.0.0-dev.1/ProjectTracker.dmg) | [ZIP](https://github.com/vasyadiagnost/project-tracker-2.0/releases/download/v2.0.0-dev.1/ProjectTracker.app.zip) | [Выпуск для Mac](https://github.com/vasyadiagnost/project-tracker-2.0/releases/tag/v2.0.0-dev.1) |

Выберите один файл для своей системы. Перед обновлением сделайте [резервную копию](docs/user/BACKUP.md).

- **Windows.** Распакуйте весь комплект через EXE или из ZIP. Откройте `ProjectTracker.exe`. Системные зависимости и порядок проверки описаны в [инструкции для Windows](docs/engineering/WINDOWS.md). Подписи Authenticode нет.
- **Mac.** Откройте образ DMG и перенесите `ProjectTracker.app` в «Программы». Сборка проверена на macOS 27.0.1. Подпись локальная (ad hoc), без Developer ID и нотариального заверения Apple. [Инструкция для Mac](docs/engineering/MACOS.md).

## Возможности

- [Проекты и задачи](docs/user/DAILY.md) с фазами, ответственными, сроками и заметками.
- [Диаграмма Ганта](docs/user/PLANNING.md), зависимости и пересчёт прогноза по фактическому выполнению. Исходный план сохраняется для сравнения.
- [Яндекс Календарь](docs/user/YANDEX.md) с двусторонней синхронизацией сроков через CalDAV. Подключение в «Настройки → Яндекс Календарь». Google Календарь отключён.
- [Уведомления](docs/user/NOTIFICATIONS.md), [утренние сводки и напоминания MAX](docs/user/MAX_STARTUP.md). Автоотправка по умолчанию выключена. Для MAX нужен Edge Stable на Windows или Chrome Stable на Mac.
- Сводки по задачам, экспорт PDF и XLSX, резервное копирование и восстановление.

## Сборка

В Actions доступны два независимых задания с ручным запуском из основной ветки публичного репозитория.

- [Project Tracker Windows](https://github.com/vasyadiagnost/project-tracker-2.0/actions/workflows/windows-public.yml) собирает x64, проверяет основной EXE и помощник MAX, формирует переносимый архив и распаковщик.
- [Project Tracker macOS](https://github.com/vasyadiagnost/project-tracker-2.0/actions/workflows/macos-public.yml) собирает приложение для Apple Silicon, проверяет архитектуру и подпись, формирует DMG и ZIP.

[Руководство](docs/user/README.md) · [Все выпуски](https://github.com/vasyadiagnost/project-tracker-2.0/releases) · [Уведомления о сторонних компонентах](THIRD_PARTY_NOTICES.md)

Права на Project Tracker сохраняются за правообладателем. Условия использования сторонних компонентов приведены отдельно.
