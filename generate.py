#!/usr/bin/env python3
"""Генерує .rsc файли налаштувань для всіх пристроїв зі значень у .env.

Результат кладеться в каталог generated/ (він у .gitignore, бо файли містять паролі):
rb4011.rsc, ac3-1.rsc, ac3-2.rsc, ax3-1.rsc, ax3-2.rsc, ...

Wi-Fi мережа за замовчуванням одна: обидва діапазони (2.4 і 5 ГГц) мають один SSID, і клієнт сам
обирає діапазон. З параметром --show-separate генеруються дві окремі мережі: SSID для 2.4 ГГц і
той самий SSID із суфіксом -5g для 5 ГГц.

Діапазон адрес, які видає DHCP на RB4011, задається параметром --lease-range (за замовчуванням 20-254,
тобто 192.168.89.20-192.168.89.254).

З параметром --ipv6 RB4011 отримує префікс IPv6 від провайдера (DHCPv6-PD) і роздає його клієнтам через SLAAC,
разом із файрволом IPv6. З параметром --clone-mac ether1 (WAN) отримує MAC-адресу WAN_MAC із .env.

Використання: python3 generate.py [--show-separate [true|false]] [--lease-range ПОЧАТОК-КІНЕЦЬ]
                                  [--ipv6 [true|false]] [--clone-mac [true|false]] [--env .env] [--out generated]
Залежностей немає, потрібен лише Python 3.
"""
import argparse
import re
import sys
from pathlib import Path

import compat

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"

LAN_PREFIX = "192.168.89."  # підмережа LAN, роутер має адресу LAN_PREFIX + 1
DEFAULT_LEASE_RANGE = "20-254"
DEFAULT_MIN_SIGNAL = "-80"
PLACEHOLDER_PASSWORDS = {"change-me", "change-me-too"}
MAC_RE = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


class ConfigError(Exception):
    pass


def load_env(path):
    """Читає файл формату KEY=VALUE. Лапки навколо значення знімаються, екранування всередині немає."""
    if not path.is_file():
        raise ConfigError("Файл %s не знайдено. Створіть його: cp .env.example .env" % path)
    values = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep:
            raise ConfigError("%s:%d: очікується рядок виду KEY=VALUE" % (path, number))
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def routeros_escape(value):
    """Екранує рядок для використання всередині "..." у скриптах RouterOS.

    Символи \\, ", $ та ? мають спеціальне значення, тому перед ними ставиться зворотна скісна риска.
    """
    for char in ("\\", '"', "$", "?"):
        value = value.replace(char, "\\" + char)
    return value


def parse_count(env, key, errors):
    raw = env.get(key, "2")
    try:
        count = int(raw)
    except ValueError:
        errors.append("%s має бути цілим числом, зараз: %r" % (key, raw))
        return 0
    if count < 0 or count > 20:
        errors.append("%s має бути від 0 до 20, зараз: %d" % (key, count))
        return 0
    return count


def parse_min_signal(value, errors):
    """Правило access-list для відхилення слабкого сигналу (MIN_SIGNAL, дБм) або коментар, якщо воно вимкнене."""
    if value.lower() in ("off", "none", "no", "false"):
        return "# Мінімальний рівень сигналу вимкнено (MIN_SIGNAL=off), правило не створюється"
    try:
        level = int(value)
    except ValueError:
        errors.append("MIN_SIGNAL має бути цілим числом дБм (наприклад -80) або off, зараз: %r" % value)
        return ""
    if not -100 <= level <= -50:
        errors.append("MIN_SIGNAL має бути від -100 до -50 дБм, зараз: %d" % level)
        return ""
    return "add action=reject signal-range=-120..%d comment=min-signal" % level


def standalone_signal_rules(value):
    """Правила access-list самостійної точки: на відміну від одного reject, правило accept з signal-range
    відключає і вже підключеного клієнта, коли його сигнал виходить за поріг (документація MikroTik, Access list)."""
    if value.lower() in ("off", "none", "no", "false"):
        return "# Мінімальний рівень сигналу вимкнено (MIN_SIGNAL=off), правила не створюються"
    return ("/interface wifi access-list\n"
            "add action=accept signal-range=%d..0 allow-signal-out-of-range=10s comment=min-signal\n"
            "add action=reject comment=min-signal-reject" % int(value))


def standalone_devices(config):
    """Самостійні точки доступу hAP ac3, кількість AC3_COUNT."""
    result = []
    for index in range(1, config["AC3_COUNT"] + 1):
        values = {key: config[key] for key in ("ADMIN_PASSWORD", "WIFI_PASSWORD", "COUNTRY")}
        values.update(IDENTITY="ac3-%d" % index, SSID=config["SSID_2G"],
                      SIGNAL_RULES=standalone_signal_rules(config["MIN_SIGNAL"]))
        result.append((values["IDENTITY"], "ap.rsc.tpl", values))
    return result


def parse_bool(value):
    """Тип параметра для argparse: true/false, yes/no, 1/0 (без урахування регістру)."""
    lowered = value.strip().lower()
    if lowered in ("true", "yes", "1"):
        return True
    if lowered in ("false", "no", "0"):
        return False
    raise argparse.ArgumentTypeError("очікується true або false, зараз: %r" % value)


def parse_lease_range(value):
    """Тип параметра --lease-range для argparse: "ПОЧАТОК-КІНЕЦЬ", де числа це останні октети адрес (2-254).

    Повертає кортеж (початок, кінець). Адреса .1 належить роутеру, .0 і .255 — службові.
    """
    match = re.fullmatch(r"\s*(\d{1,3})\s*-\s*(\d{1,3})\s*", value)
    if not match:
        raise argparse.ArgumentTypeError("очікується формат ПОЧАТОК-КІНЕЦЬ, наприклад 20-254, зараз: %r" % value)
    start, end = int(match.group(1)), int(match.group(2))
    if not (2 <= start <= 254 and 2 <= end <= 254):
        raise argparse.ArgumentTypeError("межі діапазону мають бути від 2 до 254 (.1 займає роутер), зараз: %d-%d" % (start, end))
    if start > end:
        raise argparse.ArgumentTypeError("початок діапазону (%d) більший за кінець (%d)" % (start, end))
    return start, end


def validate(env, show_separate, lease_range, ipv6=False, clone_mac=False):
    """Перевіряє значення з .env і повертає налаштування для підстановки в шаблони."""
    errors = []

    def required(key):
        value = env.get(key, "")
        if not value:
            errors.append("%s не задано в .env" % key)
        elif "\n" in value or "\r" in value:
            errors.append("%s не може містити переносів рядка" % key)
        return value

    admin_password = required("ADMIN_PASSWORD")
    wifi_password = required("WIFI_PASSWORD")
    ssid = required("WIFI_SSID")
    country = env.get("WIFI_COUNTRY", "") or "Ukraine"
    min_signal = env.get("MIN_SIGNAL", "").strip() or DEFAULT_MIN_SIGNAL

    if admin_password in PLACEHOLDER_PASSWORDS:
        errors.append("ADMIN_PASSWORD містить значення-приклад з .env.example, задайте свій пароль")
    if wifi_password in PLACEHOLDER_PASSWORDS:
        errors.append("WIFI_PASSWORD містить значення-приклад з .env.example, задайте свій пароль")
    if wifi_password and not 8 <= len(wifi_password) <= 63:
        errors.append("WIFI_PASSWORD має бути від 8 до 63 символів, зараз: %d" % len(wifi_password))
    # SSID не довший за 32 байти (у режимі окремих мереж разом із суфіксом -5g)
    if ssid and show_separate and len((ssid + "-5g").encode("utf-8")) > 32:
        errors.append("WIFI_SSID задовгий: SSID для 5 ГГц (з суфіксом -5g) має вміщатися в 32 байти")
    elif ssid and len(ssid.encode("utf-8")) > 32:
        errors.append("WIFI_SSID задовгий: SSID має вміщатися в 32 байти")

    min_signal_rule = parse_min_signal(min_signal, errors)

    wan_mac = env.get("WAN_MAC", "").strip()
    if clone_mac:
        if not wan_mac:
            errors.append("з --clone-mac потрібно задати WAN_MAC у .env")
        elif not MAC_RE.fullmatch(wan_mac):
            errors.append("WAN_MAC має вигляд AA:BB:CC:DD:EE:FF, зараз: %r" % wan_mac)
        elif int(wan_mac[:2], 16) & 1:
            errors.append("WAN_MAC не може бути груповою (multicast) адресою: перший байт має бути парним, зараз: %s" % wan_mac)
        elif wan_mac.replace(":", "").strip("0") == "":
            errors.append("WAN_MAC не може складатися з нулів")

    ac3_count = parse_count(env, "AC3_COUNT", errors)
    ax3_count = parse_count(env, "AX3_COUNT", errors)

    if errors:
        raise ConfigError("\n".join("  - " + message for message in errors))

    return {
        "ADMIN_PASSWORD": routeros_escape(admin_password),
        "WIFI_PASSWORD": routeros_escape(wifi_password),
        "SSID_2G": routeros_escape(ssid),
        # В режимі однієї мережі SSID для 5 ГГц збігається з SSID для 2.4 ГГц
        "SSID_5G": routeros_escape(ssid + "-5g" if show_separate else ssid),
        "COUNTRY": routeros_escape(country),
        "MIN_SIGNAL_RULE": min_signal_rule,
        "MIN_SIGNAL": min_signal,
        "POOL_RANGE": "%s%d-%s%d" % (LAN_PREFIX, lease_range[0], LAN_PREFIX, lease_range[1]),
        "LEASE_COUNT": lease_range[1] - lease_range[0] + 1,
        "WIFI_MODE": ("окремі мережі: 2.4 ГГц і 5 ГГц (-5g)" if show_separate
                      else "одна мережа, клієнт сам обирає діапазон"),
        "AC3_COUNT": ac3_count,
        "AX3_COUNT": ax3_count,
        "IPV6": ipv6,
        "WAN_MAC": wan_mac.upper() if clone_mac else "",
    }


def render(template_name, values):
    text = (TEMPLATES / template_name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{%s}}" % key, str(value))
    leftover = sorted(set(PLACEHOLDER_RE.findall(text)))
    if leftover:
        raise ConfigError("У шаблоні %s лишилися непідставлені параметри: %s" % (template_name, ", ".join(leftover)))
    return text


def devices(config):
    """Повертає список (ім'я файлу, шаблон, параметри). Імена пристроїв унікальні в межах мережі."""
    common = {key: config[key] for key in (
        "ADMIN_PASSWORD", "WIFI_PASSWORD", "SSID_2G", "SSID_5G", "COUNTRY", "POOL_RANGE", "WIFI_MODE", "MIN_SIGNAL_RULE")}
    rb_values = dict(common, IDENTITY="rb4011")
    # Необов'язкові блоки RB4011 лежать окремими шаблонами; без параметра на їхньому місці лишається порожній рядок
    rb_values["IPV6_CONFIG"] = render("rb4011-ipv6.rsc.tpl", {}).rstrip("\n") if config["IPV6"] else "# IPv6 вимкнено (без --ipv6)"
    rb_values["CLONE_MAC_CONFIG"] = (render("rb4011-clone-mac.rsc.tpl", {"WAN_MAC": config["WAN_MAC"]}).rstrip("\n")
                                     if config["WAN_MAC"] else "# MAC-адреса WAN не змінюється (без --clone-mac)")
    result = [("rb4011", "rb4011.rsc.tpl", rb_values)]
    for index in range(1, config["AC3_COUNT"] + 1):
        identity = "ac3-%d" % index
        result.append((identity, "cap.rsc.tpl", dict(common, IDENTITY=identity, MODEL="hAP ac3", WIFI_PACKAGE="wifi-qcom-ac")))
    for index in range(1, config["AX3_COUNT"] + 1):
        identity = "ax3-%d" % index
        result.append((identity, "cap.rsc.tpl", dict(common, IDENTITY=identity, MODEL="hAP ax3", WIFI_PACKAGE="wifi-qcom")))
    return result


def main():
    compat.setup_console()
    parser = argparse.ArgumentParser(description="Генерує .rsc файли налаштувань зі значень у .env")
    parser.add_argument("--show-separate", nargs="?", const=True, default=False, type=parse_bool, metavar="true|false",
                        help="створити окремі мережі для 2.4 і 5 ГГц (SSID і SSID-5g). Без параметра або з false "
                             "створюється одна мережа, клієнт сам обирає діапазон")
    parser.add_argument("--lease-range", type=parse_lease_range, default=parse_lease_range(DEFAULT_LEASE_RANGE),
                        metavar="ПОЧАТОК-КІНЕЦЬ",
                        help="діапазон адрес для DHCP: останні октети, від 2 до 254 (за замовчуванням %s, тобто %s%s-%s%s)"
                             % (DEFAULT_LEASE_RANGE, LAN_PREFIX, DEFAULT_LEASE_RANGE.split("-")[0],
                                LAN_PREFIX, DEFAULT_LEASE_RANGE.split("-")[1]))
    parser.add_argument("--ipv6", nargs="?", const=True, default=False, type=parse_bool, metavar="true|false",
                        help="дати клієнтам публічні адреси IPv6: RB4011 запитує префікс у провайдера (DHCPv6-PD) і роздає "
                             "його через SLAAC, додається файрвол IPv6")
    parser.add_argument("--clone-mac", nargs="?", const=True, default=False, type=parse_bool, metavar="true|false",
                        help="задати WAN-порту (ether1) RB4011 MAC-адресу з WAN_MAC у .env")
    parser.add_argument("--standalone", action="store_true",
                        help="самостійні точки доступу hAP ac3 (без RB4011) з однаковою мережею та порогом сигналу; "
                             "кількість AC3_COUNT, результат у generated/ap/")
    parser.add_argument("--env", default=str(ROOT / ".env"), help="шлях до файлу .env (за замовчуванням .env біля скрипта)")
    parser.add_argument("--out", help="каталог для результату (за замовчуванням generated/, з --standalone generated/ap/)")
    args = parser.parse_args()
    if args.standalone and (args.show_separate or args.ipv6 or args.clone_mac
                            or args.lease_range != parse_lease_range(DEFAULT_LEASE_RANGE)):
        parser.error("--standalone не поєднується з --show-separate, --lease-range, --ipv6 і --clone-mac")
    if not args.out:
        args.out = str(ROOT / "generated" / "ap") if args.standalone else str(ROOT / "generated")

    try:
        config = validate(load_env(Path(args.env)), args.show_separate, args.lease_range, args.ipv6, args.clone_mac)
        rendered = [(name, render(template, values)) for name, template, values in (standalone_devices if args.standalone else devices)(config)]
    except ConfigError as error:
        print("Помилка:\n%s" % error, file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Видаляємо старі .rsc, щоб після зміни кількості пристроїв не лишалися зайві файли
    for old in out_dir.glob("*.rsc"):
        old.unlink()
    for name, text in rendered:
        path = out_dir / (name + ".rsc")
        path.write_bytes(text.encode("utf-8"))  # LF на всіх ОС
        path.chmod(0o600)  # у файлах паролі
        print("Створено %s" % path)
    if args.standalone:
        print("Самостійні точки доступу, MIN_SIGNAL: %s" % config["MIN_SIGNAL"])
        return 0
    print("Wi-Fi: %s" % config["WIFI_MODE"])
    print("DHCP: %s (%d адрес)" % (config["POOL_RANGE"], config["LEASE_COUNT"]))
    print("IPv6: %s" % ("увімкнено (DHCPv6-PD + SLAAC)" if config["IPV6"] else "вимкнено"))
    print("MAC WAN: %s" % (config["WAN_MAC"] or "не змінюється"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
