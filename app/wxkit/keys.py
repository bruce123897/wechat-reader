"""按数据库相对路径保存密钥表；平台层负责密钥库和文件保护。

格式：{"schema": 2, "db": {"contact/contact.db": hex, ...}, "img_aes": ..., "img_xor": ...}。
旧版单钥匙在逐库验证成功后自动升级，原 keys.bin 保留为 keys.bin.bak。
"""
import glob
import json
import os
from pathlib import PurePosixPath

from . import crypto, platform


class KeyFileValidationError(ValueError):
    """A safe diagnostic about the contents of an imported key file."""


def _read(acct):
    blob = platform.secret_fetch(acct)
    from_file = blob is None
    if from_file:
        try:
            with open(acct.keyfile, 'rb') as f:
                blob = platform.secret_unprotect(f.read())
        except (OSError, ValueError):
            return {}, False
    try:
        data = json.loads(blob.decode())
        return (data if isinstance(data, dict) else {}), from_file
    except (ValueError, UnicodeDecodeError, AttributeError):
        return {}, False


def _raw(value):
    try:
        key = bytes.fromhex(value)
        return key if len(key) == 32 else None
    except (ValueError, TypeError):
        return None


def _rel(acct, path):
    rel = os.path.relpath(path, acct.db).replace('\\', '/')
    if rel == '..' or rel.startswith('../') or PurePosixPath(rel).is_absolute():
        raise ValueError('数据库必须位于当前账号的 db_storage 下')
    return rel


def _matching(acct, candidates):
    table = {}
    for path in sorted(glob.glob(os.path.join(acct.db, '**', '*.db'), recursive=True)):
        for raw in candidates:
            try:
                valid = crypto.check_key(raw, path)
            except OSError:
                continue
            if valid:
                table[_rel(acct, path)] = raw.hex()
                break
    return table


def _persist(acct, data, backup=False):
    os.makedirs(acct.home, exist_ok=True)
    blob = json.dumps(data, ensure_ascii=False).encode('utf-8')
    if platform.secret_store(acct, blob):
        if platform.secret_fetch(acct) != blob:
            raise OSError('密钥库写入回读不一致，旧文件保持不变')
        if backup:
            os.replace(acct.keyfile, acct.keyfile + '.bak')
        return
    if platform.secret_fetch(acct) is not None:
        raise OSError('密钥库更新失败，旧内容保持不变；请检查钥匙串访问权限后重试')
    tmp = acct.keyfile + '.tmp'
    moved = False
    try:
        with open(tmp, 'wb') as f:
            f.write(platform.secret_protect(blob))
        platform.secure_file(tmp)
        if backup:
            os.replace(acct.keyfile, acct.keyfile + '.bak')
            moved = True
        os.replace(tmp, acct.keyfile)
    except BaseException:
        if moved:
            os.replace(acct.keyfile + '.bak', acct.keyfile)
        raise
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def load(acct):
    """读取密钥表，并在旧单钥匙验证成功时自动迁移。"""
    data, from_file = _read(acct)
    if isinstance(data.get('db'), str):
        raw = _raw(data['db'])
        table = _matching(acct, [raw]) if raw else {}
        data = dict(data, db=table)
        if table:
            data['schema'] = 2
            _persist(acct, data, backup=from_file)
    return data


def save(acct, **kv):
    """合并保存字段；单钥匙只填入通过第一页校验的数据库。"""
    old, from_file = _read(acct)
    legacy = isinstance(old.get('db'), str)
    table = old.get('db', {})
    if legacy:
        raw = _raw(table)
        table = _matching(acct, [raw]) if raw else {}
    table = dict(table) if isinstance(table, dict) else {}
    db = kv.pop('db', None)
    if isinstance(db, str):
        raw = _raw(db)
        matches = _matching(acct, [raw]) if raw else {}
        if not matches:
            raise ValueError('数据库密钥没有通过任何库的第一页校验')
        table.update(matches)
    elif db is not None:
        if not isinstance(db, dict):
            raise ValueError('数据库密钥表格式错误')
        for rel, value in db.items():
            if not isinstance(rel, str) or not _raw(value):
                raise ValueError('数据库密钥表格式错误')
            path = os.path.join(acct.db, *rel.replace('\\', '/').split('/'))
            if _rel(acct, path) != rel:
                raise ValueError('数据库密钥表路径必须是标准相对路径')
            if not crypto.check_key(_raw(value), path):
                raise ValueError(f'数据库密钥未通过第一页校验：{rel}')
        table.update(db)
    data = dict(old, schema=2, db=table)
    data.update({k: v for k, v in kv.items() if v is not None})
    _persist(acct, data, backup=legacy and from_file)


def database_paths(acct):
    """枚举可做第一页校验的加密数据库；排除空文件和明文 SQLite。"""
    paths = []
    for path in sorted(glob.glob(os.path.join(acct.db, '**', '*.db'), recursive=True)):
        try:
            with open(path, 'rb') as stream:
                first = stream.read(crypto.PAGE)
        except OSError as error:
            raise OSError('读不到微信数据库，请给终端开启完全磁盘访问权限后重试。') from error
        if len(first) == crypto.PAGE and not first.startswith(crypto.SQLITE_HEADER):
            paths.append(path)
    return paths


def probe_db(acct):
    """拿一个肯定存在的库验证用户提供的已有密钥。"""
    for rel in ('contact/contact.db', 'session/session.db', 'message/message_0.db'):
        path = os.path.join(acct.db, *rel.split('/'))
        if os.path.exists(path) and os.path.getsize(path) >= crypto.PAGE:
            return path
    raise SystemExit('!! 账号目录里没有可用的数据库')


def db_key(acct, src=None):
    """返回指定库的已验证钥匙；缺项时试已有钥匙并持久化补表。"""
    src = src or probe_db(acct)
    rel = _rel(acct, src)
    def stored():
        table = load(acct).get('db', {})
        if not isinstance(table, dict):
            table = {}
        candidates = list(dict.fromkeys([table.get(rel)] + list(table.values())))
        for value in candidates:
            raw = _raw(value)
            if raw and crypto.check_key(raw, src):
                if table.get(rel) != value:
                    save(acct, db={rel: value})
                return raw
        return None

    raw = stored()
    if raw:
        return raw
    raise SystemExit(f'!! 没有可用的数据库密钥：{rel}。可用 wx key --file 导入本机已有密钥文件。')


def import_file(acct, path):
    """Validate an explicitly selected DPAPI or JSON file against the selected account."""
    from pathlib import Path

    blob = Path(path).read_bytes()
    if not blob.lstrip().startswith(b'{'):
        blob = platform.secret_unprotect(blob)
    data = json.loads(blob)
    if not isinstance(data, dict):
        raise KeyFileValidationError('密钥文件须为 JSON 对象。')
    stored = data.get('db')
    values = stored.values() if isinstance(stored, dict) else [stored]
    candidates = list(dict.fromkeys(raw for value in values if (raw := _raw(value))))
    if not candidates:
        raise KeyFileValidationError('文件里没有可用格式的聊天数据库密钥。仅有图片密钥无法同步聊天。')
    matches = _matching(acct, candidates)
    if not matches:
        raise KeyFileValidationError('文件中的数据库密钥未通过当前账号校验。')
    save(acct, db=matches, **{key: data[key] for key in ('img_aes', 'img_xor') if key in data})
    return len(matches)


def image_keys(acct):
    """返回图片的 AES bytes 和异或整数。"""
    data = load(acct)
    aes, xor = data.get('img_aes'), data.get('img_xor')
    return (aes.encode()[:16] if aes else None), (int(xor) if xor not in (None, '') else None)
