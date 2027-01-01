# Project Tracker 2.0 для Windows x64

## Первый запуск

1. Откройте [выпуск для Windows](https://github.com/vasyadiagnost/project-tracker-2.0/releases/tag/v2.0.0-dev.1-windows). Выберите **ProjectTracker-Setup-x64.exe** или переносимый **ProjectTracker-2.0.0.dev1-windows-x64.zip**. Внутри обоих файлов одинаковое приложение.
2. Скачайте рядом файл SHA256SUMS.txt. В PowerShell выполните `Get-FileHash .\ProjectTracker-Setup-x64.exe -Algorithm SHA256` или подставьте имя ZIP. Сравните результат со строкой своего файла. При расхождении остановитесь.
3. Откройте EXE и выберите короткий путь в доступной вам папке. Для ZIP используйте команду «Извлечь всё». Сохраните все вложенные папки, в том числе `_internal` и `MAX`.
4. Откройте **ProjectTracker.exe** из распакованной папки от обычного пользователя. Для удобства можно создать ярлык.

Комплект предназначен для 64-разрядной Windows на процессорах Intel и AMD. Нужны системные .NET Framework 4.8, Microsoft Edge WebView2 Runtime и библиотеки Microsoft Visual C++ v14 x64. Для работы MAX нужен установленный Microsoft Edge Stable. Python и Node.js устанавливать пользователю не требуется. EXE без подписи Authenticode. При предупреждении Windows проверьте источник и контрольную сумму. Сохраняйте защиту системы включённой.

## Данные и обновление

Рабочий профиль создаётся в `%LOCALAPPDATA%\ProjectTracker\Work`. В новом профиле пустой список задач и проектов и служебный контакт «Я». Входы и автоматическая отправка MAX по умолчанию отсутствуют. Подключения настраиваются в «Настройках». Секреты защищены Windows DPAPI для текущего пользователя. [Подключение Яндекс Календаря](../user/YANDEX.md) · [Напоминания MAX](../user/MAX_STARTUP.md).

Для обновления сделайте [резервную копию](../user/BACKUP.md), закройте приложение и распакуйте новый выпуск отдельно. Существующий рабочий профиль сохранится. Распаковщик не регистрирует службы и автозагрузку. Для удаления программы закройте её и удалите папку с распакованным комплектом. Данные профиля хранятся отдельно.

## Сборка из исходников

На Windows x64 используйте чистую копию репозитория в коротком пути, CPython 3.12.10 x64, Node.js 22.22.2 с npm и .NET Framework 4.8 с компилятором C#. В PowerShell выполняйте по одной команде и остановитесь при первой ошибке.

```powershell
python -I -B scripts/macos_source_check.py
python -m venv .venv
.\.venv\Scripts\python.exe -I -B scripts/windows_prepare.py
npm.cmd ci --prefix frontend --ignore-scripts --no-audit --no-fund
npm.cmd --prefix frontend test
.\.venv\Scripts\python.exe -I -B scripts/build_windows.py
.\.venv\Scripts\python.exe -I -B scripts/audit_windows.py
.\.venv\Scripts\python.exe -I -B scripts/windows_package.py --directory dist
.\.venv\Scripts\python.exe -I -B scripts/windows_setup.py --directory dist
(Start-Process -FilePath .\dist\ProjectTracker-Setup-x64.exe -ArgumentList '--verify' -WindowStyle Hidden -PassThru -Wait).ExitCode
```

Ожидаемый код проверки распаковщика равен 0. Для проверки чистого дерева на обеих системах используется общий скрипт `macos_source_check.py`. В GitHub Actions для Windows предусмотрено отдельное задание с ручным запуском.
