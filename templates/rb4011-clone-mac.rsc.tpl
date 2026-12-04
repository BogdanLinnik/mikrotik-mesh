# MAC-адреса WAN-порту (параметр --clone-mac, WAN_MAC у .env), напр. для провайдера, який прив'язує доступ до MAC.
# Стоїть перед DHCP-клієнтами, щоб вони одразу працювали з новою адресою.
/interface ethernet set ether1 mac-address={{WAN_MAC}}
