# {{IDENTITY}}: hAP ac3, самостійна точка доступу (без CAPsMAN і RB4011)
# Згенеровано generate.py --standalone зі шаблону templates/ap.rsc.tpl. Не редагуйте цей файл, змінюйте шаблон або .env.
# Потрібно: RouterOS 7.24.5, увімкнений пакет wifi-qcom-ac.
# Кабель від точки йде в LAN-порт наявного роутера (будь-який порт точки). НЕ вмикайте точку напряму в кабель
# провайдера: тут немає NAT і файрвола, адреси клієнтам видає той роутер.
#
# Як застосувати (спершу резервна копія: /export show-sensitive file=backup-{{IDENTITY}}):
#   1. Завантажте цей файл у Files на точці (WinBox: перетягнути).
#   2. /system reset-configuration no-defaults=yes skip-backup=yes run-after-reset={{IDENTITY}}.rsc

/system identity set name={{IDENTITY}}

# Міст: усі порти працюють як комутатор
/interface bridge add name=bridge protocol-mode=rstp
/interface bridge port
add bridge=bridge interface=ether1
add bridge=bridge interface=ether2
add bridge=bridge interface=ether3
add bridge=bridge interface=ether4
add bridge=bridge interface=ether5

# Захист (hardening)
/interface list add name=LAN
/interface list member add list=LAN interface=bridge
/ip service disable telnet,ftp,www,api,api-ssl
/ip neighbor discovery-settings set discover-interface-list=LAN
/tool mac-server set allowed-interface-list=LAN
/tool mac-server mac-winbox set allowed-interface-list=LAN
/user set admin password="{{ADMIN_PASSWORD}}"

# Адреса самої точки від роутера, до якого вона підключена
/ip dhcp-client add interface=bridge

# Коротка пауза, щоб пакет wifi повністю завантажився при запуску через run-after-reset
:delay 5s
/interface wifi datapath add name=dp-lan bridge=bridge
# ft=no: швидкий роумінг 802.11r між незалежними точками не працює
/interface wifi security add name=sec-main authentication-types=wpa2-psk,wpa3-psk passphrase="{{WIFI_PASSWORD}}" ft=no
/interface wifi channel add name=ch-main skip-dfs-channels=all
/interface wifi configuration add name=cfg-main ssid="{{SSID}}" country="{{COUNTRY}}" security=sec-main datapath=dp-lan channel=ch-main

# Правила стоять перед увімкненням радіо
{{SIGNAL_RULES}}

# Обидва радіо (2.4 і 5 ГГц) з однією мережею
/interface wifi set [find] configuration=cfg-main configuration.manager=local disabled=no
