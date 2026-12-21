# pip-bridge: разрешения Claude Code на брелоке Pip

Claude Code перед вопросом «разрешить?» вызывает хук `PermissionRequest`. Хук (curl) отдаёт запрос мосту
на `127.0.0.1:8770`, мост по Bluetooth показывает его на Pip и ждёт кнопку до 60 с:
верхняя — разрешить, нижняя — отклонить (как решит прошивка). Если Pip не подключён, режим Claude на брелоке
выключен, никто не нажал или что-то сломалось — мост сразу отвечает пустотой, и Claude Code показывает обычный
вопрос в терминале. Мост не может ни задержать Claude Code дольше таймаута, ни сломать его: при выключенном мосте
curl просто ничего не возвращает.

`AskUserQuestion` и `ExitPlanMode` на брелок не отправляются никогда (им нужен ответ, а не «да/нет»).

## Установка (macOS)

1. **Окружение.** В папке `bridge/`:
   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
   (для тестов ещё `.venv/bin/pip install pytest`, запуск: `.venv/bin/python -m pytest -q`).

2. **Найти Pip.** В приложении **Терминал** (не внутри Claude: там у процесса нет права на Bluetooth, и macOS
   его убивает):
   ```sh
   .venv/bin/python -m pipbridge --scan
   ```
   При первом запуске macOS спросит доступ Терминала к Bluetooth — разрешить. Pip должен быть в списке
   (`Claude-Pip` или `Pip`, `connected yes`, `claude-svc yes`). Если `claude-svc no` — у брелока старая прошивка
   или macOS помнит старый набор сервисов: «Забыть устройство» в настройках Bluetooth и подключить заново.
   Если Pip в списке не один кандидат, запомните его id и добавляйте `--device <id>`.

3. **Проверить связь.**
   ```sh
   .venv/bin/python -m pipbridge --send 'hello\t1'
   ```
   Ответ `<- @hello	1	<версия>	<режим>`; режим `1` — на брелоке включён режим Claude.
   Выбранный брелок запоминается в `~/.config/pip-bridge/device.json`.

4. **Запустить мост** (пока в Терминале, чтобы видеть лог):
   ```sh
   .venv/bin/python -m pipbridge -v
   curl -s http://127.0.0.1:8770/status
   ```
   В `status`: `connected`, `mode`, сколько запросов ждут ответа и последние ответы.

5. **Подключить хук к Claude Code.**
   ```sh
   .venv/bin/python -m pipbridge.install            # добавить (копия: settings.json.pip-backup)
   .venv/bin/python -m pipbridge.install --dry-run  # только показать результат
   .venv/bin/python -m pipbridge.install --uninstall
   ```
   Установщик трогает только свою запись в `~/.claude/settings.json` (блок из `hooks.json`); повторный запуск
   ничего не меняет. Перезапустите сессии Claude Code (или откройте `/hooks`), чтобы хук подхватился.

6. **Автозапуск.** Остановите мост из шага 4 (Ctrl+C) и выполните в Терминале:
   ```sh
   ./autostart.sh install
   ```
   Скрипт соберёт `~/Applications/PipBridge.app` (нужен clang из Command Line Tools), поставит LaunchAgent и
   дождётся Пипа. macOS спросит доступ PipBridge к Bluetooth — разрешить. Обёртка нужна потому, что процессу из
   launchd без описания Bluetooth в Info.plist macOS доступ не даёт.
   Проверить: `./autostart.sh status`, убрать: `./autostart.sh uninstall`, лог: `~/Library/Logs/pip-bridge.log`.
   Если папка `bridge/` переехала — повторить `install`.

7. **Проверка.** В Claude Code попросите выполнить команду, требующую разрешения: на Pip появится проект,
   инструмент и кратко что именно (команда, имя файла, домен). Кнопка — и Claude Code продолжает без вопроса
   в терминале; отказ приходит Claude с текстом «Отклонено на брелоке Pip».

## Что где

- `pipbridge/proto.py` — строки протокола (TAB между полями, экранирование `\\`, `\t`, `\n`), куски ≤180 байт,
  краткое описание запроса.
- `pipbridge/core.py` — очередь запросов, таймауты, `cancel`, `ping` каждые 30 с (нет `@pong` 10 с — переподключение).
- `pipbridge/ble.py` — поиск Pip (уже подключённые к macOS устройства с сервисом Claude, затем скан по имени
  и UUID), переподключение через 1, 2, 5, 10 с и дальше каждые 10 с.
- `pipbridge/server.py` — HTTP: `POST /permission`, `GET /status`; любая ошибка — пустой ответ 200.
- В лог попадают только события, имя инструмента и номер запроса, не содержимое команд и файлов.
