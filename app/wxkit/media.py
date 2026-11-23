"""图片 / 视频 / 文件：从消息找到本地文件，图片解密成普通 jpg/png。

本地文件位置（<root> = 账号目录/msg）：
  图片  attach/<md5(会话)>/<年-月>/Img/<文件名>.dat   _h 高清  _t 缩略图（电脑没点开原图时只有它）
  视频  video/<年-月>/<文件名>.mp4（没下载时只有 _thumb.jpg 封面）
  文件  file/<年-月>/<原文件名>（重名时微信会加 (1)(2)）
<文件名> 由入库时从 packed_info_data 里取出，存在 msgs.extra.file。

图片 .dat 格式：
  老格式：整个文件异或一个字节
  V1/V2：文件头 07 08 56 3x 08 07 + AES长度 + 异或长度；前段 AES-ECB，中段明文，尾段异或
  V1 用固定 AES 密钥，V2 的 AES 密钥每个账号不同（wx key 获取）
  解出来如果是 wxgf（微信自家 HEVC 封装），用 ffmpeg 转成 jpg / png，结构见下面「wxgf」一节
"""
import collections
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess

from . import platform, config, keys, timeutil

V1_KEY = b'cfcd208495d565ef'


def _root(acct):
    return os.path.join(acct.path, 'msg')


def files_for(acct, row):
    """row: dict(chat, ts, kind, extra)。返回候选本地文件列表（最好的在前）。"""
    ex = json.loads(row['extra']) if isinstance(row.get('extra'), str) else (row.get('extra') or {})
    root = _root(acct)
    if row['kind'] == 'image' and ex.get('file'):
        base = os.path.join(root, 'attach', hashlib.md5(row['chat'].encode()).hexdigest(), '*', 'Img', ex['file'])
        return [p for suf in ('.dat', '_h.dat', '_t.dat') for p in glob.glob(base + suf)]
    if row['kind'] == 'video' and ex.get('file'):
        base = os.path.join(root, 'video', '*', ex['file'])
        return glob.glob(base + '.mp4') + glob.glob(base + '_thumb.jpg')
    if row['kind'] == 'file' and ex.get('name'):
        month = timeutil.fmt(row['ts'], '%Y-%m')
        stem, ext = os.path.splitext(ex['name'])
        cands = glob.glob(os.path.join(root, 'file', month, glob.escape(ex['name']))) + \
            glob.glob(os.path.join(root, 'file', month, glob.escape(stem) + '(*)' + glob.escape(ext))) + \
            glob.glob(os.path.join(root, 'file', '*', glob.escape(ex['name'])))
        size = str(ex.get('size') or '')
        seen, out = set(), []
        for p in cands:
            if p not in seen:
                seen.add(p); out.append(p)
        # 同名文件按大小挑
        out.sort(key=lambda p: (str(os.path.getsize(p)) != size,))
        return out
    return []


# ---------- 图片解密 ----------
def _is_v(b):
    return b[:4] in (b'\x07\x08V1', b'\x07\x08V2') and b[4:6] == b'\x08\x07'


def guess_xor(acct, n=40):
    """异或值可以从图片本身推出来：JPG 结尾固定是 FF D9。取多张图片投票。"""
    votes = collections.Counter()
    for p in glob.glob(os.path.join(_root(acct), 'attach', '*', '*', 'Img', '*_t.dat'))[:n * 5]:
        b = open(p, 'rb').read()
        if _is_v(b) and len(b) > 20:
            votes[b[-1] ^ 0xD9] += 1
        if sum(votes.values()) >= n:
            break
    return votes.most_common(1)[0][0] if votes else None


_IMG_MAGIC = (b'\xff\xd8\xff', b'\x89PNG', b'GIF8', b'wxgf', b'RIFF', b'BM')


def v2_samples(acct, n=5):
    """取几张 V2 图片的开头一块，用来验证候选 AES 密钥。"""
    out = []
    for p in glob.glob(os.path.join(_root(acct), 'attach', '*', '*', 'Img', '*.dat')):
        try:
            with open(p, 'rb') as f:
                b = f.read(31)
        except OSError:
            continue
        if len(b) == 31 and b[:4] == b'\x07\x08V2' and b[4:6] == b'\x08\x07':
            out.append(b[15:31])
            if len(out) >= n:
                break
    return out


def aes_fits(key, samples):
    """候选 AES 密钥解开样本后，开头是不是常见图片格式。没有样本返回 None。"""
    if not samples:
        return None
    from Crypto.Cipher import AES
    c = AES.new(key, AES.MODE_ECB)
    return all(c.decrypt(s).startswith(_IMG_MAGIC) for s in samples)


def decrypt_dat(acct, data):
    from Crypto.Cipher import AES
    if not _is_v(data):
        k = data[0] ^ 0xFF   # 老格式：JPG 开头固定 FF
        return bytes(x ^ k for x in data)
    aes, xor = keys.image_keys(acct)
    if data[3:4] == b'1':
        aes = V1_KEY
    if xor is None:
        xor = guess_xor(acct)
        if xor is not None:
            keys.save(acct, img_xor=str(xor))
    if aes is None:
        raise RuntimeError('没有图片密钥（V2 格式需要）：运行 wx key --image')
    al, xl = struct.unpack('<II', data[6:14])
    d = data[15:]
    alp = al + (16 - al % 16) if al % 16 else al + 16
    head = AES.new(aes, AES.MODE_ECB).decrypt(d[:alp])[:al]
    tail = bytes(x ^ xor for x in d[len(d) - xl:]) if xl else b''
    return head + d[alp:len(d) - xl] + tail


def _ext(b):
    return ('jpg' if b[:2] == b'\xff\xd8' else 'png' if b[:4] == b'\x89PNG' else 'gif' if b[:3] == b'GIF'
            else 'webp' if b[8:12] == b'WEBP' else 'wxgf' if b[:4] == b'wxgf' else 'bin')


class NeedFfmpeg(RuntimeError):
    """缺图片转换组件；后台会自动下载，识字不因此消耗重试次数。"""


def ffmpeg():
    """依次用：手动配置的路径、系统里装的、后台自动下载的（imageio-ffmpeg 自带的那份）。"""
    found = config.load().get('ffmpeg') or shutil.which('ffmpeg')
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


# ---------- wxgf（微信自家 HEVC 封装）----------
# 结构（2026-11-15 用 1124 张真实聊天图核过）：
#   'wxgf' + 头长 H（1 字节）+ 头 + 若干「段」。每段前 4 字节是大端长度，段本身是一条完整的
#   HEVC 码流，从 VPS 开始（00 00 00 01 40 01）。
#   普通图只有 1 段（彩色画面）。带透明通道的图（电脑截图的圆角、透明底 PNG 等）有 2 段：
#   一段灰度（SPS 的 chroma_format_idc=0）的透明遮罩，体积只有几百字节、通常排在前面；
#   一段彩色画面。v2.4.0 及以前把整个文件交给 ffmpeg 只取第一帧，取到的是遮罩，
#   所以这类图解出来一片白（遮罩全不透明）或黑白剪影（遮罩有透明处）。
VPS_START = b'\x00\x00\x00\x01\x40\x01'


def wxgf_parts(raw):
    """把 wxgf 拆成独立的 HEVC 码流列表。认不出结构时退回旧取法（从第一个起始码到结尾）。"""
    parts, end = [], 0
    for m in re.finditer(re.escape(VPS_START), raw):
        p = m.start()
        if p < 4 or p < end:
            continue
        n = struct.unpack('>I', raw[p - 4:p])[0]
        if n < 16 or p + n > len(raw):
            continue
        parts.append(raw[p:p + n])
        end = p + n
    if parts:
        return parts
    i = raw.find(b'\x00\x00\x00\x01')
    return [raw[i if i >= 0 else 0:]]


def _rbsp(nal):
    """去掉 NAL 里的防竞争字节（00 00 03 → 00 00）。"""
    out, zeros = bytearray(), 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


class _Bits:
    def __init__(self, data):
        self.d, self.i = data, 0

    def u(self, n):
        v = 0
        for _ in range(n):
            if self.i >= len(self.d) * 8:
                raise ValueError('SPS 太短')
            v = (v << 1) | ((self.d[self.i >> 3] >> (7 - (self.i & 7))) & 1)
            self.i += 1
        return v

    def ue(self):
        z = 0
        while self.u(1) == 0:
            z += 1
            if z > 31:
                raise ValueError('SPS 指数哥伦布码异常')
        return (1 << z) - 1 + self.u(z)


def hevc_info(stream):
    """读一条 HEVC 码流里第一个 SPS：返回 (chroma_format_idc, 宽, 高)；读不出返回 None。
    chroma_format_idc：0 = 灰度（wxgf 里就是透明遮罩），1 = 4:2:0 彩色。"""
    for m in re.finditer(b'\x00\x00\x01', stream):
        p = m.end()
        if p + 2 > len(stream) or (stream[p] >> 1) & 0x3f != 33:     # 33 = SPS
            continue
        nxt = stream.find(b'\x00\x00\x01', p)
        try:
            b = _Bits(_rbsp(stream[p + 2:nxt if nxt > 0 else len(stream)]))
            b.u(4)                       # sps_video_parameter_set_id
            sub = b.u(3)                 # sps_max_sub_layers_minus1
            b.u(1)                       # temporal_id_nesting
            b.u(88); b.u(8)              # general profile（88 位）+ general_level_idc
            flags = [(b.u(1), b.u(1)) for _ in range(sub)]
            if sub:
                b.u(2 * (8 - sub))       # reserved_zero_2bits
            for prof, lvl in flags:
                b.u(88 if prof else 0); b.u(8 if lvl else 0)
            b.ue()                       # sps_seq_parameter_set_id
            chroma = b.ue()
            if chroma == 3:
                b.u(1)                   # separate_colour_plane_flag
            return chroma, b.ue(), b.ue()
        except ValueError:
            return None
    return None


def _run_ff(args, what):
    ff = ffmpeg()
    if not ff:
        raise NeedFfmpeg('这张图是微信 HEVC 格式（wxgf），需要 ffmpeg 才能转；后台会自动下载，'
                         '也可以 wx config ffmpeg <路径> 指定已有的')
    r = subprocess.run([ff, '-hide_banner', '-loglevel', 'error', '-y'] + args, capture_output=True,
                       **platform.background_options())
    if r.returncode != 0:
        msg = r.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(f'ffmpeg {what}失败：' + (msg[-1] if msg else f'退出码 {r.returncode}'))
    return r.stdout


def _has_transparency(mask_file):
    """遮罩里有没有真正透明的像素（解成灰度原始数据看最小值）。解不出就当不透明。"""
    try:
        raw = _run_ff(['-f', 'hevc', '-i', mask_file, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                      '解透明遮罩')
    except RuntimeError:
        return False
    return bool(raw) and min(raw) < 250


def save_wxgf(raw, out_base):
    """wxgf → 普通图片，返回路径：不透明的出 out_base.jpg，带透明的出 out_base.png。失败抛 RuntimeError。"""
    parts = wxgf_parts(raw)
    info = [hevc_info(x) for x in parts]
    masks = [x for x, i in zip(parts, info) if i and i[0] == 0]
    colors = [x for x, i in zip(parts, info) if not (i and i[0] == 0)]
    if not colors:            # 全是灰度：图本身就是黑白的，取最大那段
        colors, masks = [max(parts, key=len)], []
    color = max(colors, key=len)
    tmp = []
    try:
        cf = out_base + '.color.hevc'; tmp.append(cf)
        with open(cf, 'wb') as f:
            f.write(color)
        if masks:
            mf = out_base + '.alpha.hevc'; tmp.append(mf)
            with open(mf, 'wb') as f:
                f.write(max(masks, key=len))
            if _has_transparency(mf):
                out = out_base + '.png'
                try:
                    _run_ff(['-f', 'hevc', '-i', cf, '-f', 'hevc', '-i', mf, '-filter_complex',
                             '[0:v][1:v]alphamerge,format=rgba', '-frames:v', '1', out], '合成透明图')
                    if os.path.getsize(out) > 0:
                        return out
                except (RuntimeError, OSError):
                    pass             # 合成不了就退回只出彩色画面
        out = out_base + '.jpg'
        _run_ff(['-f', 'hevc', '-i', cf, '-frames:v', '1', '-q:v', '2', out], '转 jpg ')
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise RuntimeError('ffmpeg 没有生成图片')
        return out
    finally:
        for f in tmp:
            try:
                os.remove(f)
            except OSError:
                pass


def save_image(acct, src, out_base):
    """解密一张 .dat 到 out_base.<扩展名>，返回路径。"""
    with open(src, 'rb') as f:
        raw = decrypt_dat(acct, f.read())
    ext = _ext(raw)
    if ext == 'wxgf':
        return save_wxgf(raw, out_base)
    with open(out_base + '.' + ext, 'wb') as f:
        f.write(raw)
    return out_base + '.' + ext


def export(acct, row, out_dir):
    """把一条图片/视频/文件消息对应的本地文件放到 out_dir。返回 (路径, 说明)。"""
    fs = files_for(acct, row)
    if not fs:
        return None, '本地没有（电脑版没下载过）'
    os.makedirs(out_dir, exist_ok=True)
    name = f"{timeutil.fmt(row['ts'], '%m%d-%H%M%S')}_{row.get('local_id', '')}"
    src = fs[0]
    note = '缩略图' if src.endswith(('_t.dat', '_thumb.jpg')) else ''
    if row['kind'] == 'image':
        # 按 原图 → 高清 → 缩略图 依次试；原图解不出时退到下一份并在说明里写清
        errs = []
        for i, f in enumerate(fs):
            try:
                p = save_image(acct, f, os.path.join(out_dir, name))
            except Exception as e:
                errs.append(f'{os.path.basename(f)[-10:]}：{e}')
                continue
            thumb = f.endswith('_t.dat')
            n = '缩略图' if thumb else ''
            if i:
                n = f"原图解不出（{errs[0]}），用了{'缩略图' if thumb else '高清图'}"
            return p, n
        raise RuntimeError('；'.join(errs))
    dst = os.path.join(out_dir, name + '_' + os.path.basename(src))
    shutil.copy2(src, dst)
    return dst, note
