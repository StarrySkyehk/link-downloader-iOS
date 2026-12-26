"""两端共用的报错打码，进入任务和反馈前应用。"""
import re

# 网址参数、Cookie 里常见的敏感名字（不分大小写，允许下划线、点、短横线分隔的前缀：design= 不会被当成 sign=）
_NAMES = (
    'upload_id', 'sign', 'signature', 'sig', 'lsig', 'upsig', 'ssig', 'token', 'access_token', 'refresh_token', 'id_token',
    'auth_key', 'authkey', 'auth_token', 'auth', 'key', 'wts', 'w_rid', 'hdnts', 'hdnea', 'policy', 'key-pair-id',
    'x-amz-signature', 'x-amz-credential', 'x-amz-security-token', 'x-goog-signature', 'x-oss-signature',
    'pwd', 'passwd', 'password', 'pass', 'passcode', 'pass_code', 'code', 'csrf', 'csrf_token',
    'pwd_id', 'fid_token', 'pass_code_token', 'file_token', 'share_token',
    'sessdata', 'bili_jct', 'dedeuserid', 'dedeuserid__ckmd5', 'buvid3', 'buvid4', 'sid',
    'sessionid', 'sessionid_ss', 'sid_tt', 'sid_guard', 'ttwid', 'passport_csrf_token', 'ct0', 'kuaishou.web.cp.api_st',
    'sapisid', 'apisid', 'hsid', 'ssid', 'login_info', 'bduss', 'bduss_bfess', 'stoken', '__puus', '__pus',
    'bdstoken', 'sekey', 'randsk', 'st', 'uniid',       # 网盘接口的网址里带的（百度、夸克、123云盘）
)
_KEYS = '|'.join(re.escape(n) for n in sorted(_NAMES, key=len, reverse=True))
# 优先匹配整段引号，允许转义引号、空格以及换行，避免只抹掉第一个词。
_ESCAPED = re.compile(
    r"""(?i)(?<![\w.\-])((?:[\w.\-]+[_.-])?(?:""" + _KEYS +
    r"""|__secure-[\w\-]+|(?:set-)?cookie|authorization)\\+["']\s*[:=]\s*)(\\+)(["']).*?(?:(?<!\\)\2\3|$)""", re.S)
# 查询串的逗号和右括号也是值的一部分，不能按结构化日志的字段边界截断。
_QUERY = re.compile(
    r"""(?i)(?<=[?&])((?:[\w.\-]+[_.-])?(?:""" + _KEYS +
    r"""|__secure-[\w\-]+)=)[^&;\s'"<>#]+""")
_PARAM = re.compile(
    r"""(?i)(?<![\w.\-])((?:[\w.\-]+[_.-])?(?:""" + _KEYS +
    r"""|__secure-[\w\-]+|(?:set-)?cookie|authorization)["']?\s*[:=]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^&;\s'"<>#,}\]]+)"""
)
_HEADER = re.compile(r'(?i)\b((?:set-)?cookie|authorization)\b(["\']?\s*[:=]\s*)[^\r\n]+')
_FRAGMENT = re.compile(r"""(?i)(https?://[^\s'"<>#]+)#[^\s'"<>]*""")
_USERINFO = re.compile(r"""(?i)((?:https?|socks[45]h?)://)[^\s/'"<>@]+@""")
_HOME = re.compile(r'(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s:*?"<>|]+')


def redact(text):
    if not text:
        return text
    if '=' in text or ':' in text:
        if '\\' in text:
            text = _ESCAPED.sub(lambda m: m.group(1) + '***', text)
        text = _QUERY.sub(lambda m: m.group(1) + '***', text)
        text = _PARAM.sub(lambda m: m.group(1) + '***', text)
        text = _HEADER.sub(lambda m: f'{m.group(1)}{m.group(2)}***', text)
    if ':' in text:
        if '#' in text:
            text = _FRAGMENT.sub(r'\1', text)
        if '@' in text:
            text = _USERINFO.sub(r'\1***@', text)
        text = _HOME.sub('%USERPROFILE%', text)
    return text
