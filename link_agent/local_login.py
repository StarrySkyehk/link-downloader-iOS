"""只读使用软件里保存的网站登录。每次只在内存里解开当前网站的那一份，不回写、不续期、不看别的文件。"""
import http.cookiejar
import re
import time

from app import login_check, secure_store

from .desktop import shares_login
from .runtime import Problem, check_local, read_regular, real
from .site_session import PORTALS
from .tiktok_media import NAME as PLAYBACK_NAME

LIMIT = 256 * 1024
BROKEN = Problem('login', '软件里保存的登录读不出来。')
EXPIRED = Problem('login_expired', '软件里没有这个网站的有效登录。')
DOMAIN_SITE = {domain: site for site, domains in PORTALS.items() for domain in domains}


def parse_rows(raw, site):
    """只取这个网站自己域名下的记录。不放宽域、路径、有效期或 Secure 标记，格式不对的那一条不用。"""
    if not raw or len(raw) > LIMIT:
        raise BROKEN
    try:
        lines = raw.decode('utf-8-sig').split('\n')
    except UnicodeError:
        raise BROKEN from None
    rows = {}
    for line in lines:
        line = line.removesuffix('\r')
        http_only = line.startswith('#HttpOnly_')
        if not line.strip() or (line.startswith('#') and not http_only):
            continue
        fields = line.removeprefix('#HttpOnly_').split('\t')
        if len(fields) != 7:
            raise BROKEN
        domain, include, path, secure, expires, name, value = fields
        domain = domain.lower()
        # 没有名字的记录不能当请求头字段用。短期播放标记只属于签发它的那一次请求，也不拿来用。
        if (DOMAIN_SITE.get(domain.removeprefix('.')) != site or not name
                or site == 'TikTok' and name == PLAYBACK_NAME):
            continue
        if (include not in ('TRUE', 'FALSE') or secure not in ('TRUE', 'FALSE')
                or domain.startswith('.') and include != 'TRUE'
                or not re.fullmatch(r'/[\x21-\x7e]{0,1023}', path)
                or not re.fullmatch(r'[0-9]{0,11}', expires)
                or not re.fullmatch(r"[!#$%&'*+\-.^_\x60|~0-9A-Za-z]{1,256}", name)
                or not re.fullmatch(r'[\x21-\x3a\x3c-\x7e]{0,8192}', value)
                or name.startswith(('__Host-', '__Secure-')) and secure != 'TRUE'
                or name.startswith('__Host-') and (include != 'FALSE' or path != '/')):
            continue
        expiry = int(expires or '0') or None
        if not value or expiry and expiry <= time.time():
            continue
        if include == 'TRUE' and not domain.startswith('.'):
            domain = '.' + domain
        if len(rows) >= 256:
            raise BROKEN
        # 分区的和普通的可以同名，存文件时分不出来。和软件自己用的时候一样，以后面的为准。
        rows[domain, path, name] = http.cookiejar.Cookie(
            0, name, value, None, False, domain, include == 'TRUE', domain.startswith('.'),
            path, True, secure == 'TRUE', expiry, expiry is None, None, None,
            {'HttpOnly': None} if http_only else {})
    cookies = list(rows.values())
    # 登录有没有效由网站说了算。这里只看有没有登录后才有的那几项，避免把访客记录当成已登录。
    primary = PORTALS[site][0]
    if not cookies or primary in login_check.SITES and not login_check.login_cookies(primary, cookies):
        raise EXPIRED
    if sum(len(c.name) + len(c.value) + 3 for c in cookies) > 32768:
        raise BROKEN
    return cookies


def site_login(runtime, site):
    """用户在软件里打开了「用软件里的网站登录」才读。没打开时连登录目录都不访问。"""
    if not shares_login(runtime.desktop):
        return []
    try:
        folder = real(runtime.desktop)
        path = folder / 'cookies' / f'site_{PORTALS[site][0]}.bin'
        if site == '哔哩哔哩' and check_local(folder / 'bilibili.bin').exists():
            path = folder / 'bilibili.bin'
        if not check_local(path).exists():
            return []
        data = read_regular(path, LIMIT + 4096)
        if not data.startswith(secure_store.MAGIC):
            raise BROKEN
        return parse_rows(secure_store.unprotect(data), site)
    except (OSError, TypeError, ValueError):
        raise BROKEN from None
