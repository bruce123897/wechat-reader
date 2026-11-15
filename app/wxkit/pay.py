"""转账按单号去重、方向判定及紧凑汇总。"""
import json

from . import timeutil
from .query import extra


def transfers(db, since, until=None, chat=None):
    """转账按单号去重。返回 [{ts, chat, dir(+1 收 / -1 付), amount, state, tid, memo}]。
    方向：发起转账的人是付款方，点“收款”的人是收款方（全部历史上两者 100% 一致）。
    “已收款”那条消息里的 receiver 字段不是收款人，不能用。"""
    by = {}
    for r in db.msgs(chat=chat, since=since, until=until, kinds=['transfer']):
        ex = extra(r)
        tid = ex.get('tid') or f'id{r["id"]}'
        t = by.setdefault(tid, {'ts': r['ts'], 'chat': r['chat'], 'amount': ex.get('amount'), 'tid': tid,
                                'subs': set(), 'memo': ex.get('memo') or '', 'pay': 0, 'acc': 0})
        sub = ex.get('paysub'); group = r['chat'].endswith('@chatroom')
        t['subs'].add(sub)
        if sub == '1':
            t['pay'] = -1 if r['is_me'] else 1 if ex.get('receiver') == db.me or not group else 0
        elif sub in ('3', '8'):
            t['acc'] = 1 if r['is_me'] else -1 if not group else 0
    out = []
    for t in by.values():
        pay, acc = t.pop('pay'), t.pop('acc')
        t['dir'] = pay or acc
        if not t['dir']:
            continue   # 群里别人之间的转账，跟我无关
        s = t.pop('subs')
        t['state'] = '已退还' if '4' in s else '已收款' if s & {'3', '8'} else '待收款'
        out.append(t)
    return sorted(out, key=lambda t: t['ts'])



def show(db, a, since, until, out):
    chat = db.chat(a.who) if a.who else None
    ts = transfers(db, since, until, chat)
    if a.amount is not None:
        ts = [t for t in ts if t['amount'] is not None and abs(t['amount'] - a.amount) < 0.005]
    if a.json:
        print(json.dumps([dict(t, chat_name=db.display(t['chat']), time=timeutil.fmt(t['ts'], '%Y-%m-%d %H:%M:%S'))
                          for t in ts], ensure_ascii=False)); return
    out(f'转账 {timeutil.fmt(since)} 起：{len(ts)} 笔（按单号去重；← 收 → 付；没写状态的都已收款）')

    def item(t, day):
        s = ('←' if t['dir'] > 0 else '→') + f"{t['amount'] or 0:g} {timeutil.fmt(t['ts'], '%H:%M' if day else '%m-%d %H:%M')}"
        s += '' if t['state'] == '已收款' else ' ' + t['state']
        s += f" 尾{t['tid'][-8:]}" if a.ids else ''
        return s + (f" 备注:{t['memo']}" if t['memo'] else '')

    if a.list:   # 逐笔时间线
        for t in ts:
            out(f"{db.display(t['chat'])} {item(t, False)}")
    by = {}
    for t in ts:
        by.setdefault(t['chat'], []).append(t)
    net = {c: sum((t['amount'] or 0) * t['dir'] for t in g if t['state'] != '已退还') for c, g in by.items()}
    if not a.list:   # 默认：每个会话一行，按净额排
        for c in sorted(by, key=lambda c: -net[c]):
            g = by[c]; prev = None; parts = []
            for t in g:
                d = timeutil.fmt(t['ts'], '%m-%d')
                parts.append(item(t, d == prev)); prev = d
            out(f"{db.display(c)} {net[c]:+g}：" + ' '.join(parts))
    if net:
        inc = sum(v for v in net.values() if v > 0); exp = sum(v for v in net.values() if v < 0)
        out(f'合计 收{inc:g} 付{-exp:g} 净{inc + exp:+g}')
    rp = [] if a.amount is not None else db.msgs(chat=chat, since=since, until=until, kinds=['redpacket'])
    if rp:
        mine = sum(1 for r in rp if r['is_me'])
        out(f'— 红包 {len(rp)} 个（我发 {mine}，收到 {len(rp) - mine}；微信不在本地存红包金额）')
    out.done('缩短 --days 或加 --who')
