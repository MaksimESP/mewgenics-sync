# Mewgenics Save Sync (PC + Android)

[Русский](#русский) | [English](#english)

Cross-device save sync launcher for **Mewgenics** (PC Steam / custom `.exe` ↔ Android port `ch.plum.mewgenics`).

---

## Русский

Бесплатная open-source утилита для автоматической синхронизации сохранений **Mewgenics** между ПК (Steam или любой `.exe`) и Android-портом (`ch.plum.mewgenics`) без root-прав.

### Возможности (v1.2.0)

- **Два сервера и языка в одном приложении:**
  - **`RU (Yandex)`** — сервер в Yandex Cloud (работает в РФ без VPN, русский интерфейс, загрузка сейвов до **25 МБ** через presigned S3 URL).
  - **`Global (Vercel)`** — глобальный сервер на Vercel (английский интерфейс).
  - **`Свой сервер`** — в настройках можно указать собственный URL и выбрать язык (`RU` / `EN`).
  - *При первом запуске сервер выбирается автоматически по языку системы.*
- **Работает «из коробки» — без ключей и настройки.** При первом запуске программа сама создаёт изолированный личный профиль в облаке (`users/u_<id>/`), защищённый HMAC-подписью.
- **Связка ПК и телефона по 6-значному одноразовому коду.** Код действует 10 минут и удаляется сразу после использования.
- **Только актуальные `*.sav`** (без захламления папкой `backups/`).
- **Защита SQLite 3.** Перед отправкой и заменой каждый файл проверяется через `PRAGMA quick_check` с атомарной заменой. При конфликте версий лаунчер спрашивает, какую версию оставить.
- **Выбор способа запуска на ПК:** **«По умолчанию (Steam)»** (`steam://rungameid/686060`) или **«На свой выбор»** (любой `Mewgenics.exe`).

### Быстрая установка и запуск

Скачайте готовые сборки на странице [GitHub Releases](https://github.com/MaksimESP/mewgenics-sync/releases):
- **Windows:** `MewgenicsSyncLauncher.exe`
- **Android:** `MewgenicsSyncLauncher.apk`

#### 1. ПК (Windows)
1. Запустите `MewgenicsSyncLauncher.exe` — профиль создастся автоматически.
2. Выберите сервер сверху: **`RU (Yandex)`** (для РФ без VPN) или **`Global (Vercel)`**.
3. В **Настройках** выберите способ запуска:
   - **По умолчанию (Steam)** — запуск через `steam://rungameid/686060`, путь к `.exe` не нужен.
   - **На свой выбор** — выберите любой `Mewgenics.exe` кнопкой `...`.
4. Папка сохранений (`%APPDATA%\Glaiel Games\Mewgenics\<SteamID>\saves`) определяется автоматически; в режиме Steam реальный SteamID имеет приоритет. Файлы `.sav` совместимы между версиями.
5. *(Рекомендуется)* Отключите **Steam Cloud** для Mewgenics (*ПКМ → Свойства → Общие → Steam Cloud*), чтобы Steam не конфликтовал с лаунчером.
6. Нажимайте **«Синхронизировать и играть»** (при желании включите автозапуск в настройках или используйте флаг `--auto`).

#### 2. Android (без root, через Shizuku / Shizuku-Next)
1. Установите **Shizuku** или **Shizuku-Next**, включите «Отладку по Wi-Fi» в меню «Для разработчиков», выполните сопряжение и нажмите **Start / Запустить**.
2. Установите `MewgenicsSyncLauncher.apk`. Если игра только что установлена — сначала один раз запустите её, чтобы создалась папка сохранений.
3. Откройте **Mewgenics Sync**, выберите тот же сервер (**`RU (Yandex)`** или **`Global (Vercel)`**) и нажмите **«Выдать доступ»** в карточке Shizuku.
4. Нажмите **«Синхронизировать и играть»** — фоновое уведомление автоматически выгрузит сейв при закрытии или сворачивании игры (плюс кнопки **«Загрузить сейчас»** и **«Остановить»**).

#### 3. Связка ПК и телефона
> **Важно:** выберите **один и тот же сервер** на ПК и телефоне (`RU (Yandex)` на обоих или `Global (Vercel)` на обоих).

1. На ПК нажмите **«Связать устройство» → «Получить 6-значный код»**.
2. На телефоне нажмите **«Связать» → «Ввести код с ПК»** и введите 6 цифр.
3. Готово — теперь оба устройства синхронизируют один общий профиль.

### Как работают конфликты
| Ситуация | Действие |
| --- | --- |
| Облако пустое | Локальный сейв автоматически загружается в облако |
| Локально нет `*.sav` | Облачный сейв автоматически скачивается |
| Изменилось только облако | Скачивается свежая версия перед запуском |
| Изменился только локальный сейв | Загружается локальная версия |
| Изменились оба | Окно выбора: **Скачать с облака** / **Загрузить локальный** / **Без синка** |

### Сборка из исходников и свой сервер
- **`server/`** — бэкенд для Vercel + Private Vercel Blob (`npm install && npm run typecheck && npm test`).
- **`yandex-server/`** — бэкенд для Yandex Cloud Always Free (Cloud Functions + Object Storage + API Gateway, presigned S3 upload до 25 МБ). Пошаговый деплой: [yandex-server/DEPLOY_YANDEX.md](yandex-server/DEPLOY_YANDEX.md).
- **`pc-launcher/`** — Python + `customtkinter` (`pip install -r requirements.txt`, `python test_pc_sync.py`, сборка через PyInstaller с `--collect-all customtkinter`).
- **`android-launcher/`** — Kotlin + Shizuku AIDL (JDK 17, AGP `9.3.3`, Gradle `9.5.0`, `compileSdk = 37`, `buildToolsVersion = "36.0.0"`).

---

## English

Free open-source launcher for automatic **Mewgenics** save synchronization between **PC (Steam or custom `.exe`)** and the **Android port (`ch.plum.mewgenics`)** without root.

### Features (v1.2.0)

- **Two built-in servers & automatic language switching in one app:**
  - **`Global (Vercel)`** — global Vercel backend (English UI).
  - **`RU (Yandex)`** — Yandex Cloud backend (works in Russia without VPN, Russian UI, supports saves up to **25 MB** via presigned S3 uploads).
  - **`Custom`** — configure your own server URL and preferred language (`EN` / `RU`).
  - *First launch automatically picks the server matching your OS language.*
- **Zero-config, keyless sync.** Automatically provisions an isolated HMAC-signed cloud profile (`users/u_<id>/`) on first run.
- **One-time 6-digit pairing code** to link PC and phone (expires in 10 minutes, deleted immediately upon use).
- **Latest `*.sav` files only** (no `backups/` bloat).
- **SQLite 3 integrity protection.** Every save is verified with `PRAGMA quick_check` before upload and after download, with atomic replacement and interactive conflict prompts.
- **PC launch mode presets:** **Default (Steam)** (`steam://rungameid/686060`) or **Custom `.exe`**.

### Quick Start

Download binaries from [GitHub Releases](https://github.com/MaksimESP/mewgenics-sync/releases):
- **Windows:** `MewgenicsSyncLauncher.exe`
- **Android:** `MewgenicsSyncLauncher.apk`

#### 1. PC (Windows)
1. Run `MewgenicsSyncLauncher.exe` — your isolated cloud profile is created automatically.
2. Pick **`Global (Vercel)`** (English UI) or **`RU (Yandex)`** (Russian UI) at the top.
3. In **Settings**, select **Default (Steam)** (`steam://rungameid/686060`) or **Custom `.exe`**. Saves in `%APPDATA%\Glaiel Games\Mewgenics\<SteamID>\saves` are detected automatically (real SteamID is prioritized in Steam mode).
4. *(Recommended)* Disable **Steam Cloud** for Mewgenics (*Right-click game → Properties → General → Steam Cloud*) to prevent conflicts.
5. Click **Sync & Play** (optional auto-launch toggle or `--auto` flag).

#### 2. Android (No Root, via Shizuku / Shizuku-Next)
1. Install and start **Shizuku** or **Shizuku-Next** via Wireless Debugging.
2. Install `MewgenicsSyncLauncher.apk`. If Mewgenics was just installed, open it once first so it creates its save folder.
3. Open **Mewgenics Sync**, choose the same server as on PC, and tap **Grant access** in the Shizuku card.
4. Tap **Sync & Play** — a foreground notification automatically uploads updated saves when the game closes or moves to background.

#### 3. Linking PC and Phone
> **Important:** Make sure both devices use the **same server** (`Global (Vercel)` on both or `RU (Yandex)` on both).

1. On PC: **Link device → Get 6-digit code**.
2. On Android: **Link → Enter code from PC** and type the 6 digits.

### Conflict Handling
| Scenario | Behavior |
| --- | --- |
| Cloud is empty | Local saves are uploaded automatically |
| Local has no `*.sav` | Cloud saves are downloaded automatically |
| Only cloud changed | Newer cloud saves are downloaded before launch |
| Only local changed | Local saves are uploaded automatically |
| Both changed | Prompt: **Download cloud** / **Upload local** / **Skip sync** |

### Self-Hosting & Building from Source
- **`server/`** — Vercel Serverless API + Private Vercel Blob (`npm install && npm run typecheck && npm test`).
- **`yandex-server/`** — Yandex Cloud Always Free backend (Cloud Functions + Object Storage + API Gateway, presigned S3 uploads up to 25 MB). Guide: [yandex-server/DEPLOY_YANDEX.md](yandex-server/DEPLOY_YANDEX.md).
- **`pc-launcher/`** — Python + `customtkinter` (`pip install -r requirements.txt`, `python test_pc_sync.py`, PyInstaller `--collect-all customtkinter`).
- **`android-launcher/`** — Kotlin + Shizuku AIDL (JDK 17, AGP `9.3.3`, Gradle `9.5.0`, `compileSdk = 37`, `buildToolsVersion = "36.0.0"`).

### Troubleshooting
- **Shizuku stops after phone reboot:** open Shizuku / Shizuku-Next and tap **Start** via Wireless Debugging (Android limitation without root).
- **Reset cloud profile:** on PC open **Settings → Create a new clean sync profile** (local saves are never deleted).
- **PyInstaller false positives:** `.exe` is packaged with PyInstaller, so some antivirus engines may trigger false positives; all source code is open and reproducible.
