# Деплой сервера в Yandex Cloud (работает в РФ без VPN)

Используются только сервисы из **вечного Free Tier** Yandex Cloud:
- **Cloud Functions**: 1 000 000 вызовов и 10 ГБ×ч в месяц бесплатно.
- **Object Storage (S3)**: 1 ГБ хранения, 10 000 `PUT`/`LIST`, 100 000 `GET` в месяц бесплатно.
- **API Gateway**: 100 000 запросов в месяц бесплатно.

> Для активации Free Tier в Yandex Cloud нужно создать платёжный аккаунт (привязать карту РФ). Чтобы точно не было неожиданных списаний, в разделе **Billing → Бюджеты** поставьте оповещение/лимит, например на **10 ₽**.

---

## Способ 1: через веб-консоль (5 минут, без CLI)

### 1. Сервисный аккаунт и статический ключ
1. Откройте [console.yandex.cloud](https://console.yandex.cloud) → ваш каталог (folder).
2. Перейдите в **Сервисные аккаунты → Создать сервисный аккаунт**:
   - Имя: `mewgenics-sync-sa`
   - Роли: **`storage.editor`** и **`functions.functionInvoker`**
3. Откройте созданный аккаунт → **Создать новый ключ → Создать статический ключ доступа**.
4. Сохраните **`key_id`** (`S3_ACCESS_KEY_ID`) и **`secret`** (`S3_SECRET_ACCESS_KEY`).

### 2. Приватный бакет Object Storage
1. Перейдите в **Object Storage → Создать бакет**.
2. Укажите уникальное имя (например, `mewgenics-saves-<вашник>`).
3. Доступ: **Ограниченный** (приватный), класс: **Стандартное**.

### 3. Cloud Function
1. Перейдите в **Cloud Functions → Создать функцию**, имя: `mewgenics-sync-fn`.
2. Среда выполнения: **`nodejs22`** (или `nodejs20`).
3. Способ загрузки кода: **ZIP-архив** → загрузите файл **`yandex-server/function.zip`**.
4. Точка входа: **`dist/handler.handler`**.
5. Память: `256 МБ`, таймаут: `30 сек`.
6. **Переменные окружения:**
   - `SYNC_TOKEN` — любая длинная случайная строка (например, 32+ символа; можно оставить вашу старую строку, если хотите совместимость со старым мастер-токеном).
   - `S3_BUCKET` — имя бакета из шага 2.
   - `S3_ENDPOINT` — `https://storage.yandexcloud.net`
   - `S3_REGION` — `ru-central1`
   - `S3_ACCESS_KEY_ID` — `key_id` из шага 1.
   - `S3_SECRET_ACCESS_KEY` — `secret` из шага 1.
7. Нажмите **Создать версию** и скопируйте **ID функции**. *(Делать функцию публичной не нужно — её вызывает API Gateway от имени сервисного аккаунта.)*

### 4. API Gateway
1. Перейдите в **API Gateway → Создать API-шлюз**, имя: `mewgenics-sync-gw`.
2. В поле **Спецификация** вставьте содержимое **`yandex-server/openapi.template.yaml`**, заменив:
   - `${FUNCTION_ID}` на ID вашей функции;
   - `${SERVICE_ACCOUNT_ID}` на ID сервисного аккаунта `mewgenics-sync-sa`.
3. Нажмите **Создать** — в карточке шлюза появится **Служебный домен** вида:
   ```
   https://d5dxxxxxxxxxxxx.apigw.yandexcloud.net
   ```
4. Проверьте, что ссылка открывается в браузере **без VPN** (покажет страницу **Mewgenics Save Sync**).

---

## Способ 2: автоматически через `yc` CLI

Если установлен Yandex Cloud CLI (`yc init` уже выполнен):
```powershell
cd yandex-server
.\deploy-yc.ps1
```
Скрипт сам соберёт `function.zip`, создаст сервисный аккаунт, бакет, функцию, API Gateway, выведет итоговый URL и протестирует `POST /api/auth/register`.

---

## Сборка `function.zip` вручную
```powershell
cd yandex-server
npm install
npm test
npm run pack
```
Файл `function.zip` создаётся с прямыми слешами `/` (совместим с Linux Cloud Functions).
