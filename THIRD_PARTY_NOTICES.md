# Project Tracker 2.0 · сторонние компоненты

Права на исходный Project Tracker остаются у правообладателя. Лицензии отдельных библиотек применяются к соответствующим компонентам. Сохраняйте этот файл вместе с каталогом `docs/licenses/`.

* [Тексты лицензий приложения](docs/licenses/Runtime.txt) включают CPython и его компоненты, зависимости Python, React, Tailwind CSS, Lucide и Feather. Для [инструментов разработки, сборки и тестирования](docs/licenses/Tooling.txt) тексты приведены отдельно.
* Microsoft WebView2 SDK 1.0.3856.49 · [LICENSE](docs/licenses/WebView2-1.0.3856.49-LICENSE.txt) и [NOTICE](docs/licenses/WebView2-1.0.3856.49-NOTICE.txt). Системная среда WebView2 Runtime предоставляется Microsoft отдельно.
* В комплекте Windows уведомления для помощника MAX, Playwright и Node.js находятся в файле `MAX/THIRD_PARTY_NOTICES.md` и вложенной папке лицензий. Microsoft Edge поставляется отдельно.
* Вариант macOS arm64 с MAX использует Playwright и входящий в его состав Node.js, cryptography, cffi и pycparser. Для сборки предусмотрены дополнительные уведомления в `macOS-NOTICES.txt` и файлы лицензий в `playwright/driver`. Установленный Google Chrome используется отдельно и не поставляется с приложением. [Состав и проверка](docs/engineering/MACOS.md).
* [MAX Sender 1.0.0](docs/licenses/MAX-Sender-1.0.0.txt) · MIT, Copyright (c) 2026 vasyadiagnost. Уведомление распространяется на использованные фрагменты компонента.
* [proxy_tools 0.1.0 / Werkzeug](docs/licenses/proxy_tools-0.1.0.txt) · BSD-3-Clause для исходного фрагмента. Для кода с указанием MIT также приведён текст ниже.
* [Дополнительные уведомления Windows](docs/licenses/Embedded-Windows.txt) · компоненты CPython, термины PyInstaller, Adobe Glyph List и встроенные компоненты библиотек.
* [OpenSSL 3.0.16](docs/licenses/OpenSSL-3.0.16.txt) · Apache-2.0, Copyright © The OpenSSL Project Authors. Поставляется в составе CPython для Windows.
* SQLite · [public domain](https://www.sqlite.org/copyright.html).

## Pillow

Portions of this software are copyright © 2026 The FreeType Project (https://freetype.org). All rights reserved.

This software is based in part on the work of the Independent JPEG Group.

## Additional MIT notices

* proxy_tools · Copyright (c) 2013 by Armin Ronacher (adapted by Jonathan Tushman 2014).
* domJSON.js 0.1.2 in pywebview · Copyright (c) 2013 Alex Zaslavsky.
* Native Promise Only 0.8.1 · (c) Kyle Simpson.
* Symbol-ES6 0.1.2 · Copyright (c) 2017-2018 Rousan Ali.

MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
