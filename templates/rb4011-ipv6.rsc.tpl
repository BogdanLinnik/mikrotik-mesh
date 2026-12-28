# IPv6 (параметр --ipv6): префікс від провайдера (DHCPv6-PD) роздається клієнтам через SLAAC
# Файрвол IPv6 створюється до отримання адрес: у RouterOS він порожній, тому без цих правил пристрої в LAN були б доступні з інтернету
/ipv6 firewall filter
add chain=input action=accept connection-state=established,related,untracked
add chain=input action=drop connection-state=invalid
add chain=input action=accept protocol=icmpv6
add chain=input action=accept protocol=udp dst-port=546 src-address=fe80::/10 in-interface-list=WAN comment=dhcpv6-client
add chain=input action=accept in-interface-list=LAN
add chain=input action=drop
add chain=forward action=accept connection-state=established,related,untracked
add chain=forward action=drop connection-state=invalid
add chain=forward action=accept protocol=icmpv6
add chain=forward action=accept in-interface-list=LAN
add chain=forward action=drop
# Адреса WAN і маршрут за замовчуванням приходять через router advertisement провайдера, тому його приймаємо.
/ipv6 settings set accept-router-advertisements=yes
/ipv6 dhcp-client add interface=ether1 request=prefix pool-name=pool-lan6 use-peer-dns=no
/ipv6 address add from-pool=pool-lan6 interface=bridge advertise=yes
# Router advertisements лише в LAN (стандартний запис для всіх інтерфейсів вимикаємо, щоб не рекламувати префікс у бік провайдера)
/ipv6 nd set [find default=yes] disabled=yes
/ipv6 nd add interface=bridge advertise-dns=yes ra-lifetime=30m
