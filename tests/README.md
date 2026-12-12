# Проверка сборки

Запускайте из корня репозитория. Для тестов используются Python 3 и Node.js. Для проверки формы Server нужен Chrome или Chromium.

```sh
PYTHONPATH=package python3 -B -m unittest discover -s tests
node --test tests/*.cjs
python3 -B tests/test_server_browser.py
```

Чтобы проверить адаптер Network, укажите в `AWG_TEST_FIXTURES` путь к локальным копиям интерфейса. Нужные каталоги перечислены в `test_server_ui.py`. Если копий нет, две проверки будут пропущены. Файлы UniFi в репозиторий не входят.

Сетевые тесты `test_dataplane.py` и `test_server_netns.py` требуют отдельного окружения Linux ARM64 с TUN, WireGuard и изолированными сетевыми пространствами имён. Запускайте их только в тестовой среде без доступа к рабочей сети. Вторая проверка использует два виртуальных телефона и два выхода VPN.
