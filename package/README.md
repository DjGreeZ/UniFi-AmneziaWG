# AmneziaWG для UniFi · пакет установки

[Установка и удаление](https://djgreez.github.io/UniFi-AmneziaWG/installation/) · [Архитектура](https://djgreez.github.io/UniFi-AmneziaWG/architecture/) · [Релизы](https://github.com/DjGreeZ/UniFi-AmneziaWG/releases)

Это тестовая интеграция для шлюзов UniFi на ARM64 с локальным Network. Сохраните резервную копию и доступ по SSH. Установка меняет файлы интерфейса. Вы действуете на свой страх и риск.

Для установки подключитесь к шлюзу по SSH под `root` и выполните

```sh
curl -fsSL https://github.com/DjGreeZ/UniFi-AmneziaWG/releases/latest/download/install.sh | sh
```

Команда загружает стабильный релиз и сверяет SHA-256. Внутренний `package/install.sh` выполняется из распакованного пакета. Для проверки без установки добавьте к команде после `sh` аргументы `-s -- --check`.

## Сборка

В корне репозитория выполните

```sh
python3 -B package/build.py
cp package/dist/install.sh install.sh
```

В `package/dist/` появятся четыре файла для одного релиза. Загрузите их вместе до публикации и проверьте, что при загрузке через Latest доступен `install.sh`. Версия указана в `build.py`. При добавлении файлов обновляйте список `FILES`.

| Путь | Назначение |
| --- | --- |
| `bootstrap.sh.in`, `release_source.py` | Выбор релиза GitHub и проверка файлов |
| `loader.sh.in`, `install.sh`, `prepare_install.py` | Распаковка, проверка совместимости и установка |
| `service.py`, `server_*.py` | Туннели, маршрутизация и профили устройств |
| `ui_adapter.py`, `panel_service.py`, `*.js` | Вкладки Client и Server в локальном Network |
| `updater.py`, `recovery.py`, `uninstall.py` | Обновление, восстановление и удаление |
| `bin/`, `source/`, `licenses/` | ARM64-утилиты, их исходники и лицензии зависимостей |

Developed by [Roman Tselischev](https://vk.com/greez)
