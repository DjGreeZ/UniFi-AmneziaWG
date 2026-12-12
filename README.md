<p align="center">
  <img src="docs/assets/banner.png" width="100%" alt="AmneziaWG Client и Server для UniFi. На обложке UDM, UDR7, UDM Pro и UDM Pro Max">
</p>

<p align="center">
  <a href="https://djgreez.github.io/UniFi-AmneziaWG/"><strong>Сайт проекта</strong></a> &nbsp;·&nbsp;
  <a href="#установка">Установка</a> &nbsp;·&nbsp;
  <a href="#совместимость">Совместимость</a> &nbsp;·&nbsp;
  <a href="https://github.com/DjGreeZ/UniFi-AmneziaWG/releases/latest">Последний релиз</a> &nbsp;·&nbsp;
  <a href="https://djgreez.github.io/UniFi-AmneziaWG/en/installation/">English</a>
</p>

# AmneziaWG для UniFi

После установки в **Settings → VPN** появятся две вкладки. В **Client** можно отправить через VPN весь трафик телевизора или только рабочие сайты на ноутбуке. В **Server** можно подключить к домашнему шлюзу телефон и выбрать, через какой VPN он будет выходить в интернет.

> [!WARNING]
> Это независимый тестовый проект. Установка меняет файлы интерфейса UniFi. Сделайте резервную копию и сохраните доступ по SSH. Устанавливайте на свой страх и риск. Рекомендуем отключить автообновления UniFi OS и Network.

## Установка

Понадобятся шлюз UniFi на **ARM64** с локальным Network и конфиг **AmneziaWG 3.1** в формате `.conf`. [Как получить конфиг](https://djgreez.github.io/UniFi-AmneziaWG/installation/#config)

Подключитесь по SSH к **самому шлюзу** под `root`. Команда всегда выбирает последний стабильный релиз GitHub.

```sh
curl -fsSL https://github.com/DjGreeZ/UniFi-AmneziaWG/releases/latest/download/install.sh | sh
```

<details>
<summary>Проверить совместимость без установки</summary>

```sh
curl -fsSL https://github.com/DjGreeZ/UniFi-AmneziaWG/releases/latest/download/install.sh | sh -s -- --check
```

[Загрузчик](install.sh) сверяет SHA-256 пакета. В режиме проверки он не устанавливает службы и не перезапускает VPN.

</details>

Откройте UniFi по **локальному адресу шлюза** и перейдите в **Settings → VPN**. Через облачный портал `unifi.ui.com` вкладки не отображаются.

## AmneziaWG Client

Нажмите **Добавить подключение** и загрузите файл `.conf`. В UniFi появится локальный профиль WireGuard с выбранным именем. Укажите его в политике маршрутизации и включите **Kill Switch**, если при сбое VPN нужно блокировать прямой выход в интернет.

[![Client. Четыре подключения, скорость, резерв и история за сутки](docs/assets/client.png)](https://djgreez.github.io/UniFi-AmneziaWG/#client)

Добавьте до четырёх подключений с отдельными ключами. Если выбрать резерв, при сбое шлюз переключит трафик сам. Адреса и частоту проверки можно изменить в настройках Client.

<details>
<summary>Политики Client · посмотреть экран</summary>

На вкладке **Политики** видны правила UniFi. Раскройте строку для изменения одного правила или нажмите **Управлять**, чтобы переназначить сразу несколько. Значок паузы отмечает выключенные правила. На снимках показаны примеры для YouTube, Telegram, Instagram и AI. Для сервисов с несколькими доменами одного правила может оказаться мало.

![Политики Client. Фильтры, выбор выхода и Kill Switch](docs/assets/client-policies.png)

</details>

## AmneziaWG Server

Выберите **Создать сервер**, укажите доступный извне адрес, UDP-порт и подключение Client. Затем нажмите **Добавить устройство**. Для AmneziaVPN доступны QR-код и ссылка, для приложения AmneziaWG — файл `.conf`.

[![Server. Общий трафик и устройства с разными маршрутами](docs/assets/server.png)](https://djgreez.github.io/UniFi-AmneziaWG/#server)

По умолчанию у устройств общий VPN. Если основной и резервный выходы недоступны, интернет блокируется. Чтобы выбирать маршрут отдельно для каждого устройства, нажмите **Подключить к UniFi** и подтвердите создание изолированной сети. Существующие профили сохранят общий выход.

<details>
<summary>Политики устройств Server · посмотреть экран</summary>

| Режим нового устройства | Как идёт трафик |
| --- | --- |
| **Весь трафик через VPN** | В Objects создаётся правило с Kill Switch для выбранного подключения Client. |
| **По правилам UniFi** | Вы задаёте маршруты по доменам и IP в Server или в Objects. Без подходящего правила возможен прямой выход в интернет. |

![Политики Server. Правило по домену для телефона](docs/assets/server-policies.png)

Для обоих режимов нужна поддержка Objects. Новые устройства изолированы от LAN и Bonjour. Для доменных правил используйте DNS шлюза.

</details>

[Листать все экраны](https://djgreez.github.io/UniFi-AmneziaWG/#interface) · [Настройка Server](https://djgreez.github.io/UniFi-AmneziaWG/installation/#server) · [Как устроена маршрутизация](https://djgreez.github.io/UniFi-AmneziaWG/architecture/)

## Совместимость

Установщик проверяет архитектуру, системные компоненты и интерфейс Network. Ограничений по названию модели и номеру версии нет. Если версия неизвестна или старше первых проверенных сборок, появится предупреждение. VPN работает с IPv4.

| Шлюз | UniFi OS | Network | Проверено |
| --- | --- | --- | --- |
| **UDR7** | 6.0.19 | 11.1.61 | Client и Server **0.4.1** |
| UDM Pro Max | 6.0.17 | 11.0.99 | Client |
| UDM | 6.0.17 | 11.1.47, 11.0.99 | Client |
| UDM | 5.1.33 | 10.6.101 | Client |
| UDM Pro | 5.1.34 | 10.6.109 | Client |
| UDR7 | 5.1.34, 5.1.35 | 10.6.109 | Client |

Версия 0.4.1 проверена на UDR7 с Network 11.1.61. Остальные строки относятся к предыдущим релизам. Для UDM Pro Max учтено размещение движка на SSD. Новые версии UniFi требуют отдельной проверки.

## Обновление и удаление

Начиная с 0.4.1 панель раз в сутки проверяет Latest в основном репозитории и предлагает **Обновить**. Установка запускается после подтверждения. С версий 0.3.x и 0.4.0 повторите [команду установки](#установка). Подключения и ключи сохранятся. [Переход с 0.2.x](https://djgreez.github.io/UniFi-AmneziaWG/installation/#migration)

<details>
<summary>Что устанавливается на шлюз</summary>

В `/data/awg-native` хранятся движки AmneziaWG, файлы панелей, конфиги, ключи и резервная копия интерфейса. Установщик настраивает службы systemd, подключает панели к локальному Network и включает восстановление при загрузке. Внешний доступ к панелям по умолчанию выключен.

</details>

<details>
<summary>Удаление по SSH на шлюзе</summary>

Для временного удаления с сохранением ключей и настроек выполните

```sh
sh /data/awg-native/uninstall.sh
```

Для полного удаления сначала отзовите устройства Server, перенастройте или удалите связанные политики и VPN-профили в UniFi. Следующая команда удалит конфиги и ключи.

```sh
sh /data/awg-native/uninstall.sh --purge
```

Сеть AWG Server останется в UniFi. Её можно удалить отдельно, когда она больше не нужна.

</details>

---

[Инструкция](https://djgreez.github.io/UniFi-AmneziaWG/installation/) · [Частые вопросы](https://djgreez.github.io/UniFi-AmneziaWG/faq/) · [Сообщить об ошибке](https://github.com/DjGreeZ/UniFi-AmneziaWG/issues) · [Roman Tselischev](https://vk.com/greez)

На изображениях показаны демонстрационные данные. Проект не связан с Ubiquiti.
