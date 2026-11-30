"""wx 命令。每个子命令一个函数（cmd_xxx），参数定义在文件末尾的 build()。
新增命令：写一个 cmd_xxx(db, a)，再在 build() 里加一段。
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time

from . import config, render, timeutil
from .query import DB, extra, is_noise, _ctx_blocks
from .pay import transfers  # 保留脚本导入兼容

EVENT_KINDS = ('recall', 'friend_added', 'group_join', 'group_leave', 'group_rename', 'group_admin',
               'group_disband', 'payment', 'redpacket_open')


def _range(a, default):
    since = timeutil.when(a.since) if getattr(a, 'since', None) else (timeutil.when(default) if default else None)
    until = timeutil.until(a.until) if getattr(a, 'until', None) else None
    return since, until


def _out(a):
    return render.Out(0 if getattr(a, 'full', False) else a.max)


def _width(a, normal):
    return 0 if getattr(a, 'full', False) else normal


# ---------- 新消息 ----------
def _cursor_file(db):
    return os.path.join(db.acct.home, 'cursor.json')


def _freshness(db):
    """档案库落后多久了（后台没跑时提醒）。"""
    st = config.read_status()
    hb = st.get('heartbeat', 0)
    if time.time() - hb > 90:
        return f'⚠ 后台同步没在运行（上次 {timeutil.fmt(hb) if hb else "从未"}），结果可能不是最新：先 wx sync 或 wx daemon start'
    return ''


def _split_private_group(rows):
    priv, grp = [], []
    for r in rows:
        if is_noise(r['chat']):
            continue
        (grp if r['chat'].endswith('@chatroom') else priv).append(r)
    return priv, grp


def cmd_new(db, a):
    try:
        cur = json.load(open(_cursor_file(db)))['ts']
    except (OSError, ValueError, KeyError):
        cur = int(time.time()) - 7200
    since = timeutil.when(a.since) if a.since else cur
    now = int(time.time())
    rows = db.msgs(since=since, until=now + 1, not_kinds=['emoji'] if not a.full else None)
    priv, grp = _split_private_group(rows)
    out = _out(a)
    w = _freshness(db)
    if w:
        out(w)
    out(f'新消息 {timeutil.fmt(since)} → {timeutil.fmt(now)}：私聊 {len({r["chat"] for r in priv})} 人 {len(priv)} 条，'
        f'群 {len({r["chat"] for r in grp})} 个 {len(grp)} 条')
    render.by_chat(db, priv, out, _width(a, 300))
    if grp and not a.groups:
        stat = {}
        for r in grp:
            s = stat.setdefault(r['chat'], [0, []]); s[0] += 1
            if r['at'] == 'me' or (r['kind'] == 'quote' and extra(r).get('ref_who') and not r['is_me'] and _quotes_me(db, r)):
                s[1].append(r)
        out('■ 群（条数；@我 / 引用我的单列）')
        for chat, (n, hits) in sorted(stat.items(), key=lambda kv: -kv[1][0]):
            out(f'  {db.display(chat)} {n}条' + (f'，@我/引用我 {len(hits)} 条' if hits else ''))
            if hits:
                render.lines(db, hits, lambda s: out('    ' + s), _width(a, 300))
    elif grp:
        render.by_chat(db, grp, out, _width(a, 200))
    out.done('用 wx new --since 2h 缩小，或 wx read <名字> 看单个会话')
    if not a.peek:
        json.dump({'ts': now + 1}, open(_cursor_file(db), 'w'))


def _quotes_me(db, r):
    me = db.names.get(db.me)
    my_names = {me['nick'], me['remark']} - {''} if me else set()
    return extra(r).get('ref_who') in my_names


def cmd_since(db, a):
    """旧命令：某时间之后的私聊新消息（--groups 含群）。"""
    since = timeutil.when(a.when)
    rows = db.msgs(since=since, not_kinds=['emoji', 'system', 'channels'])
    priv, grp = _split_private_group(rows)
    out = _out(a)
    w = _freshness(db)
    if w:
        out(w)
    render.by_chat(db, priv + (grp if a.groups else []), out, _width(a, 300))
    out.done('时间往后挪一点，或 wx read <名字>')


def cmd_inbox(db, a):
    out = _out(a)
    since = timeutil.when(a.since) if a.since else 0
    n = a.n if a.n is not None else (10 ** 6 if a.since else 30)   # 给了 --since 就列出时间段内全部
    q = ('select * from sessions where hidden=0 and last_ts>=? ' + ('and unread>0 ' if a.unread else '') +
         'order by sort_ts desc limit ?')
    for s in db.c.execute(q, (since, n)):
        if is_noise(s['chat']):
            continue
        un = f'[未读{s["unread"]}] ' if s['unread'] else ''
        g = '群 ' if s['chat'].endswith('@chatroom') else ''
        summ = (s['summary'] or '').replace('\n', '⏎')[:60]
        if not out(f'{timeutil.fmt(s["last_ts"] or 0)} {g}{db.display(s["chat"])} {un}{summ}'):
            break
    out.done('加 -n 调小')


# ---------- 人与群 ----------
def cmd_find(db, a):
    out = _out(a)
    res = db.resolve(a.q)
    labels = dict(db.c.execute('select id, name from labels'))
    if not res:
        out(f'没找到 "{a.q}"'); return
    out('显示名 | 备注 | 昵称 | wxid | 微信号 | 类型 | 标签 | 消息数 | 最后聊天')
    for u in res[:a.n]:
        n = db.names.get(u)
        cnt, last = db.c.execute('select count(*), max(ts) from msgs where chat=?', (u,)).fetchone()
        lab = '、'.join(labels.get(int(x), x) for x in (n['labels'] or '').split(',') if x.strip().isdigit()) if n else ''
        out(' | '.join([db.display(u), n['remark'] if n else '', n['nick'] if n else '', u, n['alias'] if n else '',
                        db.kind_of(u), lab, str(cnt), timeutil.fmt(last) if last else '-']))
    if len(res) > a.n:
        out(f'…共 {len(res)} 个，加 -n 看更多')


def cmd_alias(db, a):
    if a.rm:
        db.set_alias(a.rm, remove=True)
        print(f'已删除别名：{a.rm}')
    elif a.name and a.target:
        user = db.set_alias(a.name, a.target)
        print(f'{a.name} → {db.brief(user)}')
    elif a.name or a.target:
        raise SystemExit('!! 用法：wx alias 别名 目标；wx alias；wx alias --rm 别名')
    else:
        for name, user in sorted(db.aliases().items()):
            print(f'{name} → {db.brief(user)}')


def cmd_members(db, a):
    room = db.chat(a.group)
    out = _out(a)
    rows = list(db.c.execute('select user, gnick from members where room=?', (room,)))
    hits = [(u, g) for u, g in rows if not a.q or a.q.lower() in f'{u} {g} {db.display(u)}'.lower()]
    out(f'{db.display(room)}：{len(rows)} 人' + (f'，匹配 {len(hits)}' if a.q else ''))
    for u, g in hits:
        n = db.names.get(u)
        if not out(f'{db.display(u, room)} | 群昵称:{g or "-"} | {u}' + (' | 好友' if n and n['kind'] == 'friend' else '')):
            break
    out.done('加关键词过滤：wx members 群名 关键词')


def cmd_groups(db, a):
    """某人在哪些群（只算我也在的群）。"""
    out = _out(a)
    for who in [x.strip() for x in re.split('[,，]', a.who) if x.strip()]:
        users = db.resolve(who)
        if not users:
            out(f'!! 找不到 "{who}"'); continue
        for u in users[:3]:
            rows = list(db.c.execute('select room, gnick from members where user=?', (u,)))
            rows.sort(key=lambda r: -(db.last_ts(r[0]) or 0))
            out(f'■ {db.display(u)}（{u}）在 {len(rows)} 个群')
            for room, g in rows:
                lt = db.last_ts(room)
                if not out(f'  {db.display(room)}' + (f' | 群昵称:{g}' if g else '') + f" | 最后消息 {timeutil.fmt(lt) if lt else '-'}"):
                    break
    out.done('写得更具体，或一次只查一个人')


def cmd_labels(db, a):
    out = _out(a)
    labels = list(db.c.execute('select id, name from labels'))
    by = {}
    for u, ls in db.c.execute("select user, labels from names where labels != ''"):
        for x in ls.split(','):
            if x.strip().isdigit():
                by.setdefault(int(x), []).append(u)
    for i, name in labels:
        if a.name and a.name not in name:
            continue
        us = by.get(i, [])
        out(f'{name}（{len(us)}人）' + ('：' + '、'.join(db.display(u) for u in us) if a.name else ''))
    out.done('wx labels 标签名 看成员')


# ---------- 读与搜 ----------
def _chats(db, who):
    """'张三' 或 '张三,李四'（逗号分隔多个）→ 会话 wxid 列表。"""
    parts = [x.strip() for x in re.split('[,，]', who) if x.strip()]
    return [db.chat(x) for x in parts] if len(parts) > 1 else [db.chat(who)]


def cmd_read(db, a):
    chats = _chats(db, a.who)
    out = _out(a)
    w = _freshness(db)
    if w and not a.json:
        out(w)
    rows = [r for chat in chats for r in _read_one(db, a, chat, out)]
    if a.json:
        return render.as_json(db, rows)
    out.done('用 -n、--since/--until 缩小')


def _read_one(db, a, chat, out):
    since, until = _range(a, None)
    kinds = a.kind.split(',') if a.kind else None
    note = db.history_notice(timeutil.when(a.around) if a.around else since, until, [chat])
    if note:
        print(note, file=sys.stderr) if a.json else out(note)
    if a.around:
        t = timeutil.when(a.around)
        rows = db.msgs(chat=chat, until=t, limit=a.n // 2, newest=True, kinds=kinds) + \
            db.msgs(chat=chat, since=t, limit=a.n - a.n // 2, kinds=kinds)
    elif since:
        rows = db.msgs(chat=chat, since=since, until=until, kinds=kinds, limit=None if a.all else a.n,
                       newest=not a.all)
    else:
        rows = db.msgs(chat=chat, until=until, kinds=kinds, limit=a.n, newest=True)
    if not a.json:
        out(f'■ {db.display(chat)}（{len(rows)}条' + (f'，{timeutil.fmt(rows[0]["ts"])} 起' if rows else '') + '）')
        render.lines(db, rows, out, _width(a, 800))
    return rows


def cmd_search(db, a):
    since, until = _range(a, None if a.all_time else f'{a.days_opt or a.days}d')
    chats = _chats(db, a.within) if a.within else None
    chat = chats[0] if chats and len(chats) == 1 else None
    sender = None
    if a.sender:
        sender = db.me if a.sender in ('我', 'me') else (db.resolve(a.sender) or [a.sender])[0]
    note = db.history_notice(since, until, chats)
    if note:
        print(note, file=sys.stderr) if a.json else _out(a)(note)
    rows = db.msgs(chat=chat, chats=chats if chats and not chat else None, since=since, until=until, q=a.q,
                   include_images=not a.no_img, sender=sender, kinds=a.kind.split(',') if a.kind else None, limit=a.n, newest=True)
    if a.json:
        return render.as_json(db, rows)
    out = _out(a)
    if not rows:
        out(f'没搜到（范围：{"全部" if not since else timeutil.fmt(since) + " 起"}）。可加 --days 365 或 --all-time')
        return
    if len(rows) == a.n:
        out(f'（只显示最近 {a.n} 条，-n 调大）')
    if a.ctx:   # 带上下文：每条命中前后各 N 条，» 标命中行
        blocks, hit_ids = _ctx_blocks(db, rows, a.ctx)
        out(f'命中 {len(rows)} 条，每条前后各 {a.ctx} 行（» 是命中行；相邻的已合并）：')
        for c, brows in blocks:
            if not out(f'■ {db.display(c)}'):
                break
            if not render.lines(db, brows, out, _width(a, 200), mark=hit_ids, query=a.q):
                break
        out.done('缩短 --days、调小 --ctx，或 wx read <名字> 看整段')
        return
    render.flat(db, rows, out, _width(a, 200), show_chat=not chat, query=a.q)
    out.done('加 --in 某人、--ctx N 看上下文，或缩短 --days')


def cmd_msg(db, a):
    for mid in a.ids:
        r = db.get(int(mid))
        if not r:
            print(f'#{mid} 不存在'); continue
        print(f'#{mid} {timeutil.fmt(r["ts"], "%Y-%m-%d %H:%M:%S")} {db.display(r["chat"])}｜{render.who(db, r)} [{r["kind"]}]')
        print(render.body(db, r, 0))
        ex = extra(r)
        if ex and a.extra:
            print(json.dumps(ex, ensure_ascii=False))


# ---------- 钱 ----------


def cmd_pay(db, a):
    from . import pay
    since, until = _range(a, f'{a.days}d')
    pay.show(db, a, since, until, _out(a))


def cmd_spend(db, a):
    from . import spend
    since, until = _range(a, f'{a.days}d')
    spend.show(db, a, since, until, _out(a))


# ---------- 事件 / 撤回 ----------
def cmd_events(db, a):
    since, until = _range(a, f'{a.days}d')
    if a.kind == 'recall':
        return cmd_recalls(db, a)
    kinds = a.kind.split(',') if a.kind else list(EVENT_KINDS)
    rows = db.msgs(since=since, until=until, kinds=kinds)
    rec = []
    if 'recall' in kinds:   # 撤回了、但原文已保存的
        rec = db.c.execute("select * from msgs where recalled_at>=? and kind!='recall' order by ts", (since,)).fetchall()
    out = _out(a)
    if rec:
        out(f'■ 撤回的消息（原文已保存）{len(rec)} 条')
        render.flat(db, rec, out, _width(a, 300))
    # 刷屏的两类（领红包、没捕获原文的撤回提示）只按会话计数，除非用 --kind 点名要看
    noisy = set() if a.kind else {'redpacket_open', 'recall'}
    cnt = {}
    for r in rows:
        if r['kind'] in noisy:
            cnt.setdefault(r['kind'], {}).setdefault(r['chat'], 0)
            cnt[r['kind']][r['chat']] += 1
    rest = [r for r in rows if r['kind'] not in noisy]
    if rest:
        out(f'■ 事件 {len(rest)} 条')
        render.flat(db, rest, out, _width(a, 150))
    for k, label in (('redpacket_open', '领红包'), ('recall', '撤回提示（原文未捕获）')):
        if cnt.get(k):
            top = sorted(cnt[k].items(), key=lambda kv: -kv[1])
            out(f'■ {label} {sum(cnt[k].values())} 条：' + '，'.join(f'{db.display(c)} {n}' for c, n in top[:8])
                + ('…' if len(top) > 8 else '') + f'（明细：--kind {k}）')
    if not rows and not rec:
        out('这段时间没有事件')
    out.done('缩短 --days，或 --kind friend_added,group_join')


def cmd_recalls(db, a):
    since, until = _range(a, f'{a.days}d')
    rows = list(db.c.execute('select * from msgs where (recalled_at>=? or (kind=? and ts>=?)) order by ts',
                             (since, 'recall', since)))
    if a.who:
        chat = db.chat(a.who); rows = [r for r in rows if r['chat'] == chat]
    out = _out(a)
    got = [r for r in rows if r['kind'] != 'recall']
    out(f'撤回 {len(rows)} 条，其中原文已保存 {len(got)} 条（其余是本工具开始运行前撤回的）')
    render.flat(db, got if not a.all else rows, out, _width(a, 300))
    out.done('缩短 --days')


# ---------- 统计 ----------
def cmd_stats(db, a):
    since, until = _range(a, f'{a.days}d')
    out = _out(a)
    if a.who:
        chat = db.chat(a.who)
        w, args = 'chat=? and ts>=?' + (' and ts<?' if until else ''), [chat, since] + ([until] if until else [])
        n, me, first, last = db.c.execute(f'select count(*), sum(is_me), min(ts), max(ts) from msgs where {w}', args).fetchone()
        out(f'{db.display(chat)} {timeutil.fmt(since)} 起：{n} 条（我 {me or 0}，对方 {n - (me or 0)}）'
            + (f'，{timeutil.fmt(first)} ~ {timeutil.fmt(last)}' if n else ''))
        kinds = db.c.execute(f'select kind, count(*) from msgs where {w} group by kind order by 2 desc', args).fetchall()
        out('类型：' + '，'.join(f'{k} {c}' for k, c in kinds))
        days = db.c.execute(f"select date(ts+28800,'unixepoch') d, count(*) from msgs where {w} group by d order by d desc limit 14", args).fetchall()
        out('每天：' + '，'.join(f'{d[5:]} {c}' for d, c in days))
        if chat.endswith('@chatroom'):
            top = db.c.execute(f'select sender, count(*) from msgs where {w} group by sender order by 2 desc limit 10', args).fetchall()
            out('发言最多：' + '，'.join(f'{db.display(s, chat)} {c}' for s, c in top))
        return
    rows = db.c.execute('select chat, count(*), sum(is_me), max(ts) from msgs where ts>=? group by chat order by 2 desc limit ?',
                        (since, a.n * 3)).fetchall()
    out(f'{timeutil.fmt(since)} 起最活跃的会话（总数 | 我发 | 最后）：')
    k = 0
    for chat, n, me, last in rows:
        if is_noise(chat) or (a.private and chat.endswith('@chatroom')):
            continue
        out(f'  {db.display(chat)} | {n} | {me} | {timeutil.fmt(last)}'); k += 1
        if k >= a.n:
            break


# ---------- 导出 ----------
def cmd_export(db, a):
    import csv
    import html
    import io
    chat = db.chat(a.who)
    since, until = _range(a, None)
    rows = db.msgs(chat=chat, since=since, until=until)
    name = db.display(chat)
    path = a.out or os.path.join(config.DATA, 'exports', f'{name}_{time.strftime("%Y%m%d-%H%M")}.{a.format}')
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    recs = [{'time': timeutil.fmt(r['ts'], '%Y-%m-%d %H:%M:%S'), 'sender': render.who(db, r, name),
             'kind': r['kind'], 'text': render.body(db, r, 0), 'recalled': bool(r['recalled_at'])} for r in rows]
    if a.format == 'json':
        json.dump(recs, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    elif a.format == 'csv':
        with open(path, 'w', encoding='utf-8-sig', newline='') as f:
            wr = csv.DictWriter(f, fieldnames=list(recs[0]) if recs else ['time']); wr.writeheader(); wr.writerows(recs)
    elif a.format == 'html':
        body = '\n'.join(f'<p><small>{r["time"]}</small> <b>{html.escape(r["sender"])}</b>：{html.escape(r["text"])}</p>' for r in recs)
        open(path, 'w', encoding='utf-8').write(f'<!doctype html><meta charset="utf-8"><title>{html.escape(name)}</title>'
                                                f'<body style="font-family:sans-serif;max-width:800px;margin:auto">{body}</body>')
    else:
        buf = io.StringIO()
        render.lines(db, rows, lambda s: buf.write(s + '\n') or True, 0, name)
        txt = buf.getvalue()
        if a.format == 'md':
            txt = f'# {name}\n\n' + txt.replace('\n', '  \n')
        open(path, 'w', encoding='utf-8').write(txt)
    print(f'已导出 {len(rows)} 条 → {path}')


# ---------- 媒体 ----------
def cmd_media(db, a):
    from . import media
    out_dir = a.out or os.path.join(os.environ.get('TEMP', config.DATA), 'wxkit_media')
    if a.id:
        rows = [db.get(int(i)) for i in a.id.split(',')]
    else:
        chats = _chats(db, a.who) if a.who else None   # 不写人 = 所有会话
        since, until = _range(a, None)
        rows = db.msgs(chats=chats, since=since, until=until, kinds=a.kind.split(','), limit=a.n, newest=True)
    ok = 0
    for r in rows:
        if not r:
            continue
        try:
            p, note = media.export(db.acct, dict(r), out_dir)
        except Exception as e:
            p, note = None, f'失败：{e}'
        ok += p is not None
        name = db.display(r['chat']); w = render.who(db, r, name)
        label = w if a.who and ',' not in a.who or w == name else f'{name}｜{w}'   # 跨会话时带上会话名
        print(f'{timeutil.fmt(r["ts"])} {label} [{r["kind"]}] #{r["id"]} → {p or note}'
              + (f'（{note}）' if p and note else ''))
    print(f'共 {len(rows)} 个，取到 {ok} 个。图片可以直接用 Read 工具看')


# ---------- 朋友圈 / 收藏 ----------
def cmd_sns(db, a):
    if a.download or a.backfill:
        return cmd_sns_media(db, a)
    since, until = _range(a, None)
    w, args = ['1=1'], []
    tid = a.tid
    if tid is None and a.who and a.who.startswith('tid:'):
        tid = int(a.who[4:])
    if tid is not None:
        w.append('tid=?'); args.append(tid)
    elif a.who:
        u = db.me if a.who in ('我', 'me') else (db.resolve(a.who) or [a.who])[0]
        w.append('user=?'); args.append(u)
    if since:
        w.append('ts>=?'); args.append(since)
    if a.q:
        w.append('text like ?'); args.append(f'%{a.q}%')
    try:
        rows = db.c.execute(f'select * from sns where {" and ".join(w)} order by ts desc limit ?', args + [a.n]).fetchall()
    except sqlite3.Error:
        print('还没有朋友圈数据（后台同步一次后就有）'); return
    out = _out(a)
    for r in rows:
        bits = [f'{timeutil.fmt(r["ts"])} {db.display(r["user"])}：{(r["text"] or "").replace(chr(10), "⏎")}']
        if r['media']:
            from . import snsmedia
            cd = snsmedia.cache_dir(db.acct, r['tid'])
            fs = sorted(os.path.join(cd, f) for f in os.listdir(cd)) if os.path.isdir(cd) else []
            if fs:
                bits.append(f'[图/视频{r["media"]}张已存]')
                bits.extend(fs)
            else:
                bits.append(f'[图/视频{r["media"]}张 → wx sns-media tid:{r["tid"]}]')
        if r['link']:
            bits.append(f'[链接] {r["link"][:80]}')
        if r['loc']:
            bits.append(f'📍{r["loc"]}')
        if r['likes']:
            bits.append(f'👍{r["likes"]}')
        if r['comments']:
            bits.append(f'💬{r["comments"]}')
        if r['gone']:
            bits.append('[已删除]')
        bits.append(f'(tid:{r["tid"]})')
        if not out(' '.join(bits)):
            break
    out.done('加 -n 或 --since 缩小')


def cmd_sns_media(db, a):
    from . import snsmedia
    since, until = _range(a, None)
    snsmedia.show(db, a, since, until)


def cmd_fav(db, a):
    out = _out(a)
    w, args = '1=1', []
    if a.q:
        w, args = 'text like ?', [f'%{a.q}%']
    try:
        rows = db.c.execute(f'select * from favs where {w} order by ts desc limit ?', args + [a.n]).fetchall()
    except sqlite3.Error:
        print('还没有收藏数据'); return
    for r in rows:
        if not out(f'{timeutil.fmt(r["ts"])} {db.display(r["src"]) if r["src"] else ""}：{r["text"][:_width(a, 300) or None]}'):
            break
    out.done('加关键词或 -n')


# ---------- 高级 ----------
def cmd_sql(db, a):
    q = a.query.strip()
    if not q.lower().startswith(('select', 'with', 'pragma table_info')):
        raise SystemExit('!! 只允许查询（select）')
    cur = db.c.execute(q)
    out = _out(a)
    out('\t'.join(d[0] for d in cur.description))
    for row in cur:
        if not out('\t'.join('' if v is None else str(v).replace('\n', '⏎') for v in row)):
            break
    out.done('加 limit')


# ---------- 运维 ----------


def _management(db, a):
    from . import management
    getattr(management, 'cmd_' + a.cmd)(db, a)


# ---------- 参数 ----------
NO_DB = {'status', 'doctor', 'sync', 'daemon', 'key', 'config'}


def build():
    from . import SIGN
    p = argparse.ArgumentParser(prog='wx', description=SIGN + '\n让 AI Agent 直接读电脑上的微信聊天记录（只读）。wx <命令> -h 看各命令用法。',
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('-V', '--version', action='version', version=SIGN)
    p.add_argument('--account', help='多账号时指定（wxid 或目录名开头）')
    sub = p.add_subparsers(dest='cmd', metavar='命令')

    def add(name, fn, help_, aliases=(), maxc=True):
        kw = {'help': help_} if help_ is not None else {}
        s = sub.add_parser(name, aliases=list(aliases), **kw)
        if help_ is not None and aliases:
            sub._choices_actions[-1].metavar = name  # 根帮助不展示兼容别名
        s.set_defaults(fn=fn)
        if maxc:
            s.add_argument('--max', type=int, default=config.load()['max_chars'], help='输出上限（字）')
            s.add_argument('--full', action='store_true', help='不截断')
        return s

    def rng(s, since_help='起始时间：2h / 3d / 14:00 / 10-17 / "10-17 14:00" / 今天'):
        s.add_argument('--since', help=since_help); s.add_argument('--until', help='结束时间（同上）')

    s = add('new', cmd_new, '上次看过之后的新消息（私聊全文，群只给条数和 @我）')
    s.add_argument('--since', help='从这个时间算，不用上次的位置'); s.add_argument('--groups', action='store_true', help='群消息也全文')
    s.add_argument('--peek', action='store_true', help='只看不记位置')
    s = add('since', cmd_since, None)
    s.add_argument('when'); s.add_argument('--groups', action='store_true')
    s = add('inbox', cmd_inbox, '会话列表（像微信首页）'); s.add_argument('-n', type=int, help='最多几个，默认 30')
    s.add_argument('--unread', action='store_true', help='只看有未读的'); s.add_argument('--since', help='只看这之后有消息的会话，如 24h')
    s = add('find', cmd_find, '找人/群：备注、昵称、微信号、wxid'); s.add_argument('q'); s.add_argument('-n', type=int, default=15)
    s = add('alias', cmd_alias, '列出、设置或删除账号级找人别名', maxc=False)
    s.add_argument('name', nargs='?', help='别名'); s.add_argument('target', nargs='?', help='目标备注、昵称或 wxid'); s.add_argument('--rm', metavar='别名', help='删除别名')
    s = add('read', cmd_read, '看一个会话', aliases=['msgs'])
    s.add_argument('who', help='名字或 wxid；逗号分隔可一次看多个'); s.add_argument('n', nargs='?', type=int, default=50, help='条数，默认 50'); rng(s)
    s.add_argument('--around', help='某时间点前后各 n/2 条'); s.add_argument('--kind', help='只看某类：image,file,transfer…')
    s.add_argument('--all', action='store_true', help='配合 --since：时间段内全部'); s.add_argument('--json', action='store_true')
    s = add('search', cmd_search, '全文搜索（多个词空格分开都要包含；re:开头是正则）', aliases=['grep'])
    s.add_argument('q'); s.add_argument('days', nargs='?', type=int, default=30, help='最近多少天，默认 30'); rng(s)
    s.add_argument('--no-img', action='store_true', help='不搜索图片识别文字')
    s.add_argument('--days', dest='days_opt', type=int, help='同上')
    s.add_argument('--in', dest='within', help='只在某会话里搜（逗号分隔可多个）'); s.add_argument('--from', dest='sender', help='只看某人发的（我 = 自己）')
    s.add_argument('--ctx', type=int, default=2, metavar='N', help='每条命中前后各带 N 条上下文，默认 2（--ctx 0 只看命中行；相邻自动合并，» 标命中行）')
    s.add_argument('--kind'); s.add_argument('-n', type=int, default=60); s.add_argument('--all-time', action='store_true')
    s.add_argument('--json', action='store_true')
    s = add('msg', cmd_msg, '按编号看消息全文（输出里的 #编号）'); s.add_argument('ids', nargs='+')
    s.add_argument('--extra', action='store_true', help='附带原始字段（转账单号、文件 md5 等）')
    s = add('pay', cmd_pay, '转账（按单号去重，分收支，每会话净额）+ 红包')
    s.add_argument('days', nargs='?', type=int, default=3); rng(s); s.add_argument('--who'); s.add_argument('--json', action='store_true')
    s.add_argument('--list', action='store_true', help='逐笔按时间列出（默认按会话归并）')
    s.add_argument('--ids', action='store_true', help='显示单号尾号（和微信账单对单号时用）')
    s.add_argument('--amount', type=float, help='只看这个金额的转账')
    s = add('spend', cmd_spend, '微信支付付款通知：商户付款/退款逐笔、按天、按类汇总（对照记账日报）', aliases=['bills'])
    s.add_argument('days', nargs='?', type=int, default=7, help='最近多少天，默认 7'); rng(s)
    s.add_argument('--by', default='day', choices=['day', 'cat', 'merchant', 'all'], help='按天（默认）/ 按类 / 按商户 / 全部')
    s.add_argument('--list', action='store_true', help='逐笔列出'); s.add_argument('--cat', help='只看某类（逗号分隔），如 餐饮,网购')
    s.add_argument('--ids', action='store_true', help='逐笔时带交易单号尾号'); s.add_argument('--json', action='store_true')
    s = add('events', cmd_events, '撤回、加好友、进退群、改群名等事件')
    s.add_argument('days', nargs='?', type=int, default=1); rng(s); s.add_argument('--kind')
    s.add_argument('--who', help='只看某个会话的撤回'); s.add_argument('--all', action='store_true', help='撤回筛选时也列出未捕获原文的')
    s = add('recalls', cmd_recalls, None); s.add_argument('days', nargs='?', type=int, default=7); rng(s)
    s.add_argument('--who'); s.add_argument('--all', action='store_true', help='也列出没捕获到原文的')
    s = add('members', cmd_members, '群成员'); s.add_argument('group'); s.add_argument('q', nargs='?')
    s = add('groups', cmd_groups, '某人在哪些群（逗号分隔可查多人）'); s.add_argument('who')
    s = add('labels', cmd_labels, '标签及成员'); s.add_argument('name', nargs='?')
    s = add('stats', cmd_stats, '统计：某会话的量和分布，或最活跃的会话'); s.add_argument('who', nargs='?')
    s.add_argument('--days', type=int, default=30); rng(s); s.add_argument('-n', type=int, default=20)
    s.add_argument('--private', action='store_true', help='排行只看私聊')
    s = add('export', cmd_export, '导出会话到文件（md/txt/json/csv/html）', maxc=False); s.add_argument('who'); rng(s)
    s.add_argument('--format', default='md', choices=['md', 'txt', 'json', 'csv', 'html']); s.add_argument('--out')
    s = add('media', cmd_media, '取图片/视频/文件到本地（图片自动解密）', aliases=['img'], maxc=False)
    s.add_argument('who', nargs='?'); s.add_argument('-n', type=int, default=5); rng(s)
    s.add_argument('--kind', default='image', help='image / video / file，可逗号组合'); s.add_argument('--id', help='按消息编号取')
    s.add_argument('--out', help='输出目录')
    s = add('sns', cmd_sns, '朋友圈文字及缓存媒体；--download 下载缺失媒体'); s.add_argument('who', nargs='?'); rng(s)
    s.add_argument('-n', type=int, default=10); s.add_argument('-q', help='关键词')
    s.add_argument('--download', action='store_true', help='下载缺失媒体并解密')
    s.add_argument('--tid', type=int, help='指定一条动态；也可写 tid:<数字>')
    s.add_argument('--kind', default='image', help='下载类型 image / video，可逗号组合')
    s.add_argument('--thumb', action='store_true', help='只取缩略图')
    s.add_argument('--force', action='store_true', help='忽略缓存重新下载')
    s.add_argument('--wx-ua', dest='wx_ua', action='store_true', help='下载视频时用微信 UA')
    s.add_argument('--backfill', action='store_true', help='批量回填时间范围内的图片和视频（限速）')
    s.add_argument('--json', action='store_true')
    s = add('sns-media', cmd_sns_media, None, aliases=['snsimg'], maxc=False)
    s.add_argument('who', nargs='?', help='名字，或 tid:<数字>（负号 tid 用 tid: 前缀，避免被当成参数）')
    s.add_argument('--tid', type=int, help='指定一条动态的 tid'); rng(s)
    s.add_argument('-n', type=int, default=10, help='最多几条动态，默认 10')
    s.add_argument('--kind', default='image', help='image / video，可逗号组合，默认 image')
    s.add_argument('--thumb', action='store_true', help='只取缩略图（快、小）')
    s.add_argument('--force', action='store_true', help='忽略缓存重新下载')
    s.add_argument('--wx-ua', dest='wx_ua', action='store_true', help='下载视频时用微信 UA（视频 CDN 需要；也可 wx config sns_video_ua true）')
    s.add_argument('--backfill', action='store_true', help='批量回填：扫描时间范围内所有动态，图片+视频都下载解密（限速）')
    s.add_argument('--json', action='store_true')
    s = add('fav', cmd_fav, '收藏'); s.add_argument('q', nargs='?'); s.add_argument('-n', type=int, default=20)
    s = add('sql', cmd_sql, '直接查档案库（只读 SQL；表结构见 references/internals.md）'); s.add_argument('query')
    add('status', _management, '运行状态', maxc=False)
    s = add('doctor', _management, '全面自检', maxc=False)
    s.add_argument('--report', action='store_true', help='保存诊断文本，内含本机路径和账号目录名')
    s = add('sync', _management, '立即同步一次（后台在跑时只等它跑完一轮）', maxc=False)
    s.add_argument('--reparse', action='store_true', help='整理规则更新后重新整理全部消息')
    s = add('daemon', _management, '后台同步：start / stop / install（开机自启）/ uninstall / run', maxc=False)
    s.add_argument('action', nargs='?', default='status', choices=['run', 'start', 'stop', 'install', 'uninstall', 'status'])
    s = add('key', _management, '验证或导入已有本机密钥文件', maxc=False)
    s.add_argument('--file', help='明确指定属于当前账号的 DPAPI 或 JSON 密钥文件')
    s = add('config', _management, '看/改配置：wx config [项] [值]', maxc=False); s.add_argument('k', nargs='?'); s.add_argument('v', nargs='?')
    s = add('voice', _management, '语音转写进度；--run 秒数 立即转一批', maxc=False); s.add_argument('--run', type=float)
    s.add_argument('--install', action='store_true', help='（已停用）4.0 起语音组件随安装包提供，只提示怎么补')
    return p


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding='utf-8', errors='replace')
        except AttributeError:
            pass
    p = build()
    argv = list(sys.argv[1:] if argv is None else argv)
    if '-key' in argv:
        p.error('你是不是想用 wx key？')
    a = p.parse_args(argv)
    if not getattr(a, 'fn', None):
        p.print_help(); return
    if a.account:
        os.environ['WXKIT_ACCOUNT'] = a.account
    db = None if a.cmd in NO_DB or (a.cmd == 'voice' and a.install) else DB(a.account)
    try:
        a.fn(db, a)
    except BrokenPipeError:
        pass
