"""微信支付付款通知（「微信支付」服务号，kind=paynotice）→ 逐笔、按天、按类汇总。

只覆盖微信支付推送了通知的那部分：扫码/小程序/免密扣费等商户付款、退款、每天的记账日报。
转账和红包不在这里（看 wx pay）；记账日报里的“支出/入账”是微信记账本的全口径（含转账红包），
用来对照有没有漏。分类按商户名关键词；自定义规则写在 data/customized/spend_rules.json：{"关键词": "类别", …}，优先于内置规则。
"""
import datetime as _dt
import json
import os
import re
import time

from . import config, timeutil
from .parse import PAY_GH
from .query import extra

CHATS = (PAY_GH, 'notifymessage')   # 2026-11 前付款通知在“服务通知”，之后在“微信支付”服务号

RULES = [   # (正则, 类别)；按顺序，先命中先算
    (r'拼多多|淘宝|天猫|京东|抖音|快手|唯品会|闲鱼|小铺|电商|16688|得物', '网购'),
    (r'益禾堂|蜜雪|奶茶|茶|咖啡|瑞幸|库迪|喜茶|霸王|古茗|沪上|果|鲜|饮', '饮品水果'),
    (r'食堂|汉堡|火锅|餐|饭|面|粉|烧烤|麻辣|鸡|饺|包子|快餐|小吃|蛋糕|烘焙|肯德基|麦当劳|塔斯汀|华莱士|德克士|饼|粥|串', '餐饮'),
    (r'超市|便利|小栈|商店|百货|美宜佳|罗森|全家|7-?11', '超市日用'),
    (r'电信|移动|联通|宽带|话费|流量', '话费网费'),
    (r'校园通|充电|公交|地铁|滴滴|单车|出行|打车|高德|铁路|12306|航空', '出行校园'),
    (r'深度求索|OpenAI|Anthropic|月之暗面|智谱|会员|云服务|阿里云|腾讯云', '软件订阅'),
    (r'网吧|网咖|上网|电竞|游戏|影院|电影|KTV|台球', '娱乐'),
]


def _rules():
    out = []
    try:
        with open(os.path.join(config.DATA, 'spend_rules.json'), encoding='utf-8') as f:
            out = [(re.escape(k), v) for k, v in json.load(f).items()]
    except (OSError, ValueError):
        pass
    return out + RULES


def category(merchant, item='', rules=None):
    s = f'{merchant} {item}'
    for pat, cat in rules or _rules():
        if re.search(pat, s, re.I):
            return cat
    return '其他'


def day_of(ts):
    return timeutil.fmt(ts, '%Y-%m-%d')


def notices(db, since, until=None):
    """→ (逐笔 [{ts, day, pay, dir, amount, merchant, method, item, cat, refund_of, reason, trans_id, id}],
          日报 {日期: {out, out_n, in, in_n, month_out, month_in}})。日报按“它说的那一天”归，不按推送时间。"""
    rules = _rules()
    rows = db.msgs(chats=CHATS, since=since - 2 * 86400 if since else None,
                   until=until + 2 * 86400 if until else None, kinds=['paynotice'])
    items, daily, seen = [], {}, set()
    for r in rows:
        ex = extra(r); kind = ex.get('pay')
        if kind == 'daily' and ex.get('mday'):
            push = _dt.datetime.fromtimestamp(r['ts'], timeutil.TZ)
            y = push.year - (1 if ex['month'] > push.month else 0)
            d = f"{y}-{ex['month']:02d}-{ex['mday']:02d}"
            dts = int(_dt.datetime(y, ex['month'], ex['mday'], tzinfo=timeutil.TZ).timestamp())
            if (not since or dts + 86400 > since) and (not until or dts < until):
                daily[d] = {k: ex.get(k) for k in ('out', 'out_n', 'in', 'in_n', 'month_out', 'month_in')}
            continue
        if kind not in ('expense', 'refund', 'income'):
            continue
        if (since and r['ts'] < since) or (until and r['ts'] >= until):
            continue
        # 同一条通知 2026-11 初在“服务通知”和“微信支付”里各有一份：按交易单号（没有就按时间+金额）去重
        key = (kind, ex.get('trans_id') or f"{r['ts']}|{ex.get('amount')}|{ex.get('merchant')}")
        if key in seen:
            continue
        seen.add(key)
        it = {'id': r['id'], 'ts': r['ts'], 'day': day_of(r['ts']), 'pay': kind, 'dir': ex.get('dir', -1),
              'amount': ex.get('amount') or 0, 'merchant': ex.get('merchant') or '', 'method': ex.get('method') or '',
              'item': ex.get('item') or '', 'refund_of': ex.get('refund_of') or '', 'reason': ex.get('reason') or '',
              'trans_id': ex.get('trans_id') or ''}
        it['cat'] = category(it['merchant'], it['item'], rules) if kind == 'expense' else '收款' if kind == 'income' else \
            {'redpacket': '红包退回', 'transfer': '转账退回'}.get(it['refund_of'], '退款')
        items.append(it)
    return items, daily


def earliest(db):
    r = db.c.execute(f"select min(ts) from msgs where chat in ({','.join('?' * len(CHATS))}) and kind='paynotice'",
                     CHATS).fetchone()
    return r[0] if r else None


def show(db, a, since, until, out):
    """微信支付付款通知：逐笔 / 按天 / 按类 / 按商户。"""
    items, daily = notices(db, since, until)
    if a.cat:
        items = [i for i in items if i['cat'] in a.cat.split(',')]
    if a.json:
        print(json.dumps({'items': [dict(i, time=timeutil.fmt(i['ts'], '%Y-%m-%d %H:%M:%S')) for i in items],
                          'daily_report': daily}, ensure_ascii=False)); return
    exp = [i for i in items if i['pay'] == 'expense']; ref = [i for i in items if i['pay'] == 'refund']
    inc = [i for i in items if i['pay'] == 'income']
    se, sr = sum(i['amount'] for i in exp), sum(i['amount'] for i in ref)
    first = earliest(db)
    out(f'微信支付通知 {timeutil.fmt(since)} 起：付款 {len(exp)} 笔 ¥{se:.2f}，退款/退回 {len(ref)} 笔 ¥{sr:.2f}'
        + (f'，收款码收款 {len(inc)} 笔 ¥{sum(i["amount"] for i in inc):.2f}' if inc else '')
        + (f'（档案里最早一条 {timeutil.fmt(first, "%Y-%m-%d %H:%M")}）' if first else '（档案里还没有微信支付通知）'))
    out('只含商户付款（扫码、小程序、免密扣费）、退款和收款码收款；转账/红包看 wx pay。“日报”是微信记账本全口径（含转账红包），用来对照有没有漏')
    if a.list:
        for i in items:
            sign = '-' if i['dir'] < 0 else '+'
            out(f"{timeutil.fmt(i['ts'])} {sign}¥{i['amount']:.2f} {i['merchant'] or i['reason']} [{i['cat']}]"
                + (f" {i['method']}" if i['method'] else '') + (f" {i['item']}" if i['item'] and i['pay'] == 'expense' else '')
                + (f" 尾{i['trans_id'][-8:]}" if a.ids and i['trans_id'] else ''))
    if a.by in ('day', 'all'):
        out('■ 按天（付款 | 退款 | 当天日报全口径）')
        days = sorted({i['day'] for i in items} | set(daily))
        wk = '一二三四五六日'
        for d in days:
            e = [i for i in exp if i['day'] == d]; rr = [i for i in ref if i['day'] == d]
            rep = daily.get(d)
            w = wk[time.strptime(d, '%Y-%m-%d').tm_wday]
            s = f"{d[5:]} 周{w} 付款 {len(e)}笔 ¥{sum(i['amount'] for i in e):.2f}"
            if rr:
                s += f" | 退 ¥{sum(i['amount'] for i in rr):.2f}"
            ii = [i for i in inc if i['day'] == d]
            if ii:
                s += f" | 收 ¥{sum(i['amount'] for i in ii):.2f}"
            if rep:
                s += f" | 日报 支出¥{rep['out'] or 0:.2f}/{rep['out_n']}笔 入账¥{rep['in'] or 0:.2f}/{rep['in_n']}笔"
            out(s)
    if a.by in ('cat', 'all'):
        out('■ 按类（只算付款）')
        by = {}
        for i in exp:
            by.setdefault(i['cat'], []).append(i)
        for c in sorted(by, key=lambda c: -sum(i['amount'] for i in by[c])):
            v = sum(i['amount'] for i in by[c])
            out(f"{c} {len(by[c])}笔 ¥{v:.2f}（{v / se * 100 if se else 0:.0f}%）")
    if a.by in ('merchant', 'all'):
        out('■ 按商户（只算付款）')
        by = {}
        for i in exp:
            by.setdefault(i['merchant'], []).append(i)
        for m in sorted(by, key=lambda m: -sum(i['amount'] for i in by[m])):
            out(f"{m} [{by[m][0]['cat']}] {len(by[m])}笔 ¥{sum(i['amount'] for i in by[m]):.2f}")
    out.done('缩短天数或加 --cat')
