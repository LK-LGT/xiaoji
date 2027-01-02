from datetime import UTC
from html import escape

FEISHU_STATUS_TEXT = {"sent": "已推送", "pending": "待推送", "dead": "推送失败"}

_CSS = """
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#1f2329}
header{background:#2456a6;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{font-size:18px;margin:0}main{max-width:1100px;margin:0 auto;padding:20px}
section{background:#fff;border-radius:8px;padding:18px 20px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
section h2{font-size:16px;margin:0 0 14px}
form.inline{display:inline}input[type=text],input[type=password],select{padding:7px 10px;border:1px solid #d0d5dd;border-radius:6px;font-size:14px}
button{padding:7px 14px;border:0;border-radius:6px;background:#2456a6;color:#fff;font-size:14px;cursor:pointer}
button.ghost{background:#eef1f6;color:#1f2329}button.danger{background:#d64545}
.pos-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.pos-card{border:1px solid #e4e7ec;border-radius:8px;padding:14px}
.pos-card .name{font-weight:600;font-size:15px}.pos-card .code{color:#667085;font-size:12px;margin-bottom:8px}
.pos-card .status{display:inline-block;font-size:12px;padding:2px 8px;border-radius:10px;background:#e7f6ec;color:#1a7f37;margin-left:6px}
.pos-card .status.off{background:#fdecec;color:#b42318}
.pos-card .qr img{width:160px;height:160px;display:block;margin:10px 0;border:1px solid #eef0f3;border-radius:6px}
.pos-card .qr .noconf{font-size:13px;color:#98a2b3;margin:10px 0}
.pos-card .tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.pos-card .tools a{font-size:13px;color:#2456a6}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:8px 10px;border-bottom:1px solid #eef0f3;text-align:left;white-space:nowrap}
th{color:#667085;font-weight:500;background:#fafbfc}
.filters{display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
.pager{margin-top:12px;font-size:13px;display:flex;gap:12px;align-items:center}.pager a{color:#2456a6}
.muted{color:#98a2b3;font-size:13px}
.empty{color:#98a2b3;font-size:14px;padding:18px;text-align:center}
.login-wrap{max-width:360px;margin:80px auto;background:#fff;border-radius:10px;padding:28px;box-shadow:0 2px 8px rgba(0,0,0,.08)}
.login-wrap h1{font-size:18px;margin:0 0 18px;text-align:center}.login-wrap input{width:100%;margin-bottom:12px}
.login-wrap button{width:100%}.err{color:#b42318;font-size:13px;margin-bottom:10px}
"""


def _mask_phone(phone: str) -> str:
    import re
    s = str(phone or "")
    if re.fullmatch(r"\d{11}", s):
        return s[:3] + "****" + s[-4:]
    return "****"


def _beijing_fmt(value, tz_name: str = "Asia/Shanghai") -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if isinstance(value, str):
        v = value.strip()
        if v.endswith("Z"):
            v = v[:-1] + "+00:00"
        dt = datetime.fromisoformat(v)
    else:
        dt = value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S")


def esc(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def _page(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{esc(title)}</title><style>{_CSS}</style></head><body>{body}</body></html>"
    )


def login_page(error: str = "") -> str:
    err_html = f"<div class=\"err\">{esc(error)}</div>" if error else ""
    body = (
        "<div class=\"login-wrap\"><h1>四色性格测试 · 管理台</h1>"
        f"{err_html}"
        "<form method=\"post\" action=\"/admin/login\">"
        "<input type=\"password\" name=\"password\" placeholder=\"管理口令\" autocomplete=\"current-password\" required>"
        "<button type=\"submit\">登录</button></form></div>"
    )
    return _page("四色性格测试 · 管理台 · 登录", body)


def _position_card(pos: dict) -> str:
    code = esc(pos.get("code"))
    active = bool(pos.get("active"))
    status_html = "<span class=\"status\">启用</span>" if active else "<span class=\"status off\">已停用</span>"
    toggle_text = "停用" if active else "启用"
    toggle_cls = "" if active else "ghost"
    qr_html = (
        f"<div class=\"qr\"><img src=\"/admin/positions/{code}/qrcode.png\" alt=\"测评二维码\">"
        f"<a href=\"/admin/positions/{code}/qrcode.png\" download=\"qrcode-{code}.png\">下载二维码</a></div>"
    )
    return (
        "<div class=\"pos-card\">"
        f"<div class=\"name\">{esc(pos.get('name'))}{status_html}</div>"
        f"<div class=\"code\">岗位码：{code}</div>"
        f"{qr_html}"
        "<div class=\"tools\">"
        f"<form class=\"inline\" method=\"post\" action=\"/admin/positions/{code}/toggle\">"
        f"<button class=\"{toggle_cls}\" type=\"submit\">{toggle_text}</button></form>"
        "</div></div>"
    )


def _submission_row(row: dict) -> str:
    sid = esc(row.get("id"))
    status = row.get("feishu_status", "pending")
    status_text = FEISHU_STATUS_TEXT.get(status, status)
    actions = (
        f"<form class=\"inline\" method=\"post\" action=\"/admin/submissions/{sid}/delete\">"
        "<button class=\"danger\" type=\"submit\">删除</button></form>"
    )
    if status != "sent" and row.get("event_id"):
        actions += (
            f" <form class=\"inline\" method=\"post\" action=\"/admin/outbox/{esc(row.get('event_id'))}/retry\">"
            "<button class=\"ghost\" type=\"submit\">重试推送</button></form>"
        )
    return (
        "<tr>"
        f"<td>{esc(row.get('created_at_bj'))}</td>"
        f"<td>{esc(row.get('name'))}</td>"
        f"<td>{esc(row.get('phone'))}</td>"
        f"<td>{esc(row.get('position_name'))}</td>"
        f"<td>{esc(row.get('dominant'))}</td>"
        f"<td>{esc(row.get('counts_text'))}</td>"
        f"<td>{esc(row.get('duration_text'))}</td>"
        f"<td>{esc(status_text)}</td>"
        f"<td>{actions}</td>"
        "</tr>"
    )


def dashboard_page(
    *,
    positions: list[dict],
    submissions: list[dict],
    total: int,
    page: int,
    page_size: int,
    position_filter: str,
) -> str:
    cards = "".join(_position_card(p) for p in positions)
    general_card = (
        "<div class=\"pos-card\"><div class=\"name\">通用二维码<span class=\"status\">所有启用岗位</span></div>"
        "<div class=\"code\">扫码后直接填写信息开始测评</div>"
        "<div class=\"qr\"><img src=\"/admin/qrcode.png\" alt=\"通用测评二维码\">"
        "<a href=\"/admin/qrcode.png\" download=\"qrcode-general.png\">下载二维码</a></div></div>"
    )
    positions_html = (
        f"<div class=\"pos-grid\">{general_card}{cards}</div>" if positions else
        f"<div class=\"pos-grid\">{general_card}</div><div class=\"empty\">还没有岗位，先在上方新增一个吧</div>"
    )
    rows = "".join(_submission_row(r) for r in submissions)
    if rows:
        table_html = (
            "<table><thead><tr><th>提交时间</th><th>姓名</th><th>手机号</th><th>应聘岗位</th>"
            "<th>主导类型</th><th>四色分数</th><th>用时</th><th>飞书状态</th><th>操作</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    else:
        table_html = (
            "<table><thead><tr><th>提交时间</th><th>姓名</th><th>手机号</th><th>应聘岗位</th>"
            "<th>主导类型</th><th>四色分数</th><th>用时</th><th>飞书状态</th><th>操作</th></tr></thead></table>"
            "<div class=\"empty\">暂无提交记录</div>"
        )
    pages = max(1, (total + page_size - 1) // page_size)
    export_url = "/admin/submissions/export?position=" + esc(position_filter)
    pager = (
        f"<div class=\"pager\"><span>共 {total} 条 · 第 {page}/{pages} 页</span>"
    )
    if page > 1:
        pager += f"<a href=\"/admin/submissions?position={esc(position_filter)}&page={page - 1}\">上一页</a>"
    if page < pages:
        pager += f"<a href=\"/admin/submissions?position={esc(position_filter)}&page={page + 1}\">下一页</a>"
    pager += "</div>"
    body = (
        "<header><h1>四色性格测试 · 管理台</h1>"
        "<form class=\"inline\" method=\"post\" action=\"/admin/logout\"><button class=\"ghost\" type=\"submit\">退出登录</button></form></header>"
        "<main>"
        "<section><h2>岗位管理</h2>"
        "<form class=\"filters\" method=\"post\" action=\"/admin/positions\">"
        "<input type=\"text\" name=\"name\" placeholder=\"岗位名称，如：前端工程师\" maxlength=\"30\" required>"
        "<button type=\"submit\">新增岗位</button></form>"
        f"{positions_html}</section>"
        "<section><h2>提交记录</h2>"
        "<div class=\"filters\">"
        "<form class=\"inline\" method=\"get\" action=\"/admin/submissions\">"
        f"<input type=\"text\" name=\"position\" value=\"{esc(position_filter)}\" placeholder=\"按岗位码筛选，如 p_abcd1234\">"
        "<button class=\"ghost\" type=\"submit\">筛选</button></form>"
        f"<a href=\"{export_url}\">导出 CSV</a></div>"
        "<div class=\"muted\" style=\"margin-bottom:8px\">飞书状态说明：已推送 / 待推送 / 推送失败</div>"
        f"{table_html}{pager}</section>"
        "</main>"
    )
    return _page("四色性格测试 · 管理台", body)


def report_page(submission, questions: list[dict], tz_name: str) -> str:
    import json as _json

    from . import logic

    counts = {"D": submission.d, "I": submission.i, "S": submission.s, "C": submission.c}
    report = logic.get_report(counts)
    info = report["info"]
    answers = _json.loads(submission.answers or "[]")
    q_items = []
    for i, q in enumerate(questions):
        letter = answers[i] if i < len(answers) else ""
        chosen = next((o["text"] for o in q["options"] if o["type"] == letter), "")
        q_items.append(
            f'<li style="margin-bottom:10px"><div>第{i + 1}题：{esc(q["title"])}</div>'
            f'<div class="muted">你的选择：{esc(letter)} · {esc(chosen)}</div></li>'
        )
    tie_note = f'<p class="muted">{esc(report["tieNote"])}</p>' if report.get("tied") else ""
    body = (
        f"<h1>四色性格测试 · 测评报告</h1>"
        f'<div class="card"><h2>基本信息</h2>'
        f"<p>姓名：{esc(submission.name)}</p>"
        f"<p>应聘岗位：{esc(submission.position_name)}</p>"
        f"<p>手机号：{esc(_mask_phone(submission.phone))}</p>"
        f"<p>提交时间：{esc(_beijing_fmt(submission.created_at, tz_name))}</p></div>"
        f'<div class="card"><h2>测评结果</h2>'
        f"<p><strong>{esc(info['title'])}</strong></p>"
        f'<p class="muted">主导类型：{esc(logic.dominant_text(report["tops"]))}</p>'
        f"<p>四色分数：D {submission.d} · I {submission.i} · S {submission.s} · C {submission.c}</p>"
        f"<p>{esc(info['brief'])}</p>{tie_note}"
        f"<p>{esc(info['desc'])}</p><p>{esc(info['advice'])}</p></div>"
        f'<div class="card"><h2>答题明细</h2><ol style="list-style:none;padding:0;margin:0">{"".join(q_items)}</ol></div>'
        f'<p class="muted">本测试仅供娱乐与自我了解参考，不构成心理诊断或专业建议。</p>'
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>四色性格测试 · 测评报告</title><style>"
        "body{margin:0;font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;color:#1f2329}"
        "h1{font-size:20px;margin:12px 0 16px}h2{font-size:16px;margin:0 0 10px}"
        ".card{background:#fff;border-radius:10px;padding:16px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.06)}"
        "p{margin:6px 0;line-height:1.6;font-size:14px}.muted{color:#667085;font-size:13px}li{line-height:1.6;font-size:14px}"
        "</style></head><body>" + body + "</body></html>"
    )


PRIVACY_TEXT = (
    "我们仅收集你填写的姓名和手机号，用于记录本次测评结果并发送给发起本次测评的人员，"
    "不会用于其他用途，也不会提供给第三方。请勿填写他人信息。"
)


_H5_CSS = """
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:#F7F8FA;color:#2B2B2B;
  font-family:-apple-system,BlinkMacSystemFont,"Helvetica Neue","PingFang SC","Microsoft YaHei",sans-serif}
button{font-family:inherit}
.container-form{min-height:100vh;max-width:430px;margin:0 auto;padding:45px 24px 30px;
  background:linear-gradient(180deg,#FFF7E8 0%,#F7F8FA 60%)}
.hero{display:flex;flex-direction:column;align-items:center}
.badge{padding:5px 14px;border-radius:999px;background:#fff;color:#B07A1E;font-size:12px;letter-spacing:1px;
  box-shadow:0 3px 10px rgba(176,122,30,.10)}
.title{margin-top:18px;font-size:34px;font-weight:700;letter-spacing:2px;color:#2B2B2B}
.subtitle{margin-top:10px;font-size:14px;color:#7A7A7A}
.dots{margin-top:32px;display:flex;justify-content:space-between;width:100%;padding:0 6px}
.dot-wrap{display:flex;flex-direction:column;align-items:center}
.dot{width:36px;height:36px;border-radius:50%}
.dot-d{background:linear-gradient(135deg,#FFD36E,#F5A623)}
.dot-i{background:linear-gradient(135deg,#FF8A8D,#E5484D)}
.dot-s{background:linear-gradient(135deg,#7ED9A6,#30A46C)}
.dot-c{background:linear-gradient(135deg,#86B7FF,#2F7CF6)}
.dot-label{margin-top:7px;font-size:11px;color:#6B6B6B}
.position-row{margin-top:28px;padding:14px 16px;border-radius:10px;background:#fff;
  box-shadow:0 5px 15px rgba(43,43,43,.05);display:flex;align-items:center;justify-content:space-between}
.position-label{font-size:13px;color:#9A9A9A}
.position-name{font-size:16px;font-weight:600;color:#2B2B2B}
.card-instructions{margin-top:36px;padding:20px;border-radius:12px;background:#fff;
  box-shadow:0 6px 20px rgba(43,43,43,.05)}
.card-line{position:relative;padding-left:14px;font-size:14px;line-height:32px;color:#555}
.card-line::before{content:"";position:absolute;left:0;top:13.5px;width:5px;height:5px;border-radius:50%;background:#F5A623}
.form-title{margin-top:34px;font-size:26px;font-weight:700;color:#2B2B2B;letter-spacing:1px}
.form-subtitle{margin-top:6px;font-size:13px;color:#7A7A7A}
.field{margin-top:14px;padding:12px 16px;border-radius:10px;background:#fff;box-shadow:0 5px 15px rgba(43,43,43,.05)}
.field-label{font-size:12px;color:#9A9A9A;margin-bottom:4px}
.field-input{width:100%;height:32px;font-size:16px;color:#2B2B2B;border:none;outline:none;background:transparent;padding:0}
.field-input::placeholder{color:#B8B8B8}
.agree-row{margin-top:16px;display:flex;align-items:center;cursor:pointer}
.agree-input{position:absolute;opacity:0;width:0;height:0}
.agree-box{width:18px;height:18px;border-radius:4px;border:1px solid #C9C9C9;background:#fff;color:#fff;
  font-size:12px;line-height:18px;text-align:center;flex-shrink:0}
.agree-box.is-checked{border-color:#F5A623;background:#F5A623}
.agree-text{margin-left:8px;font-size:13px;color:#555;line-height:1.5}
.privacy-link{margin-top:4px}
.link-btn{background:none;border:none;padding:0;font-size:12px;color:#B07A1E;text-decoration:underline;cursor:pointer}
.form-error{margin-top:12px;font-size:13px;color:#C0392B;min-height:0}
.btn-main{margin-top:28px;width:100%;height:48px;line-height:48px;border:none;border-radius:24px;color:#fff;
  font-size:17px;font-weight:600;letter-spacing:2px;background:linear-gradient(90deg,#F5A623 0%,#F5C05A 100%);
  box-shadow:0 6px 14px rgba(245,166,35,.30);cursor:pointer;padding:0}
.btn-main:active{opacity:.86;transform:scale(.98)}
.hint-text{margin-top:12px;text-align:center;font-size:12px;color:#9A9A9A}
.footer{margin-top:18px;text-align:center;font-size:12px;color:#9A9A9A}
.container-test{min-height:100vh;max-width:430px;margin:0 auto;padding:24px 20px 30px;display:flex;flex-direction:column}
.head{display:flex;align-items:center}
.counter-now{font-size:22px;font-weight:700;color:#2B2B2B}
.counter-total{font-size:14px;color:#9A9A9A}
.progress-track{flex:1;height:6px;margin-left:14px;border-radius:999px;background:#E8E8EC;overflow:hidden}
.progress-fill{height:100%;border-radius:999px;background:linear-gradient(90deg,#F5A623 0%,#F5C05A 100%);
  transition:width .25s ease}
.stem{margin-top:28px;font-size:20px;font-weight:600;line-height:1.5;color:#2B2B2B}
.hint{margin-top:7px;font-size:12px;color:#9A9A9A}
.group{margin-top:22px;display:flex;flex-direction:column;gap:12px}
.choice{display:flex;align-items:center;padding:17px 15px;border-radius:10px;background:#fff;
  border:1px solid #EDEDF0;cursor:pointer}
.choice.is-checked{border-color:#F5A623;background:#FFF8EC;box-shadow:0 4px 12px rgba(245,166,35,.14)}
.choice-radio{width:18px;height:18px;border-radius:50%;border:1px solid #C9C9C9;background:#fff;
  margin-right:10px;flex-shrink:0;position:relative}
.choice.is-checked .choice-radio{border-color:#F5A623;background:#F5A623}
.choice.is-checked .choice-radio::after{content:"";position:absolute;left:5px;top:5px;width:6px;height:6px;
  border-radius:50%;background:#fff}
.choice-text{font-size:15px;line-height:1.6;color:#3A3A3A}
.actions{margin-top:auto;padding-top:32px;display:flex;gap:12px}
.btn{flex:1;height:46px;line-height:46px;border-radius:23px;font-size:16px;font-weight:600;cursor:pointer;padding:0}
.btn:active{opacity:.85}
.btn-ghost{background:#fff;color:#666;border:1px solid #E2E2E6}
.btn-gradient{background:linear-gradient(90deg,#F5A623 0%,#F5C05A 100%);color:#fff;
  box-shadow:0 5px 12px rgba(245,166,35,.26);border:none}
.container-result{min-height:100vh;max-width:430px;margin:0 auto;padding:8px 0 35px;
  background:linear-gradient(180deg,#FFF7E8 0%,#F7F8FA 38%)}
.chart-wrap{width:100%}
.chart-wrap canvas{display:block;width:100%;height:280px}
.score-row{display:flex;justify-content:space-between;margin:4px 18px 16px;padding:14px 8px;border-radius:12px;
  background:#fff;box-shadow:0 5px 15px rgba(43,43,43,.05)}
.score-item{flex:1;display:flex;flex-direction:column;align-items:center}
.score-code{font-size:17px;font-weight:700}
.score-d{color:#F5A623}
.score-i{color:#E5484D}
.score-s{color:#30A46C}
.score-c{color:#2F7CF6}
.score-num{margin-top:3px;font-size:26px;font-weight:700;color:#2B2B2B}
.score-name{margin-top:3px;font-size:11px;color:#8A8A8A}
.report-card{margin:0 18px;padding:20px 18px 18px;border-radius:12px;background:#fff;
  box-shadow:0 6px 20px rgba(43,43,43,.06)}
.report-title{text-align:center;font-size:20px;font-weight:700;line-height:1.4}
.report-brief{margin-top:9px;text-align:center;font-size:14px;line-height:1.7;color:#444}
.report-tie{margin-top:10px;padding:10px 12px;border-radius:8px;background:#FFF7E8;font-size:13px;line-height:1.7;color:#8A5A00}
.report-section{margin-top:20px;padding-left:9px;border-left:4px solid #F5A623;font-size:15px;font-weight:600;
  line-height:1.3;color:#2B2B2B}
.report-text{margin-top:9px;font-size:14px;line-height:1.85;color:#555}
.advice-item{display:flex;align-items:flex-start;margin-top:10px}
.advice-index{flex-shrink:0;width:20px;height:20px;line-height:20px;text-align:center;border-radius:50%;
  background:#FFF1D6;color:#B07A1E;font-size:12px;font-weight:600}
.advice-text{margin-left:9px;flex:1;font-size:14px;line-height:1.7;color:#555}
.report-disclaimer{margin-top:22px;text-align:center;font-size:11px;line-height:1.6;color:#9A9A9A}
.sync-bar{display:none;margin:0 18px 12px;padding:10px 14px;border-radius:10px;text-align:center;font-size:13px;line-height:1.5}
.sync-syncing,.sync-pending{background:#FFF7E8;color:#B07A1E}
.sync-synced{background:#E8F5EC;color:#1E7F45}
.sync-failed,.sync-rejected{background:#FDECEC;color:#C0392B}
.sync-failed{cursor:pointer}
.result-actions{margin:20px 18px 0;display:flex;gap:12px}
.share-btn{flex:1;height:44px;line-height:44px;border-radius:22px;font-size:15px;font-weight:600;cursor:pointer;
  background:#fff;color:#B07A1E;border:1px solid #F5D9A8;padding:0}
.share-btn:active{opacity:.85}
.modal-mask{display:none;position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:10;align-items:center;justify-content:center;padding:24px}
.modal{background:#fff;border-radius:14px;padding:20px 18px;max-width:420px;width:100%}
.modal h3{margin:0 0 10px;font-size:17px;text-align:center}
.modal p{margin:0 0 16px;line-height:1.7;font-size:15px;color:#374151}
.toast{display:none;position:fixed;left:50%;top:45%;transform:translate(-50%,-50%);background:rgba(0,0,0,.75);
  color:#fff;font-size:14px;padding:10px 18px;border-radius:8px;z-index:20;max-width:80%;text-align:center}
.msg-page{text-align:center;padding:80px 24px 0}
.msg-page h1{font-size:20px;color:#2B2B2B}
.msg-page p{color:#8A8F99;font-size:15px;line-height:1.7}
"""


_H5_JS = r"""
(function () {
  var DATA = window.__DATA__;
  var TYPES = ['D', 'I', 'S', 'C'];
  var COLORS = { D: '#F5A623', I: '#E5484D', S: '#30A46C', C: '#2F7CF6' };
  var SHORT_NAMES = { D: '黄 · 行动型', I: '红 · 感染型', S: '绿 · 平和型', C: '蓝 · 思辨型' };
  var MAX_MS = 7200000;
  var TIMEOUT_MS = 10000;
  var PENDING_KEY = 'h5_pending_submission';
  var TOTAL = DATA.questions.length;
  var st = { name: '', phone: '', answers: [], index: 0, startTime: 0, pending: null, syncState: 'idle' };
  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function show(id) {
    ['v-form', 'v-test', 'v-result'].forEach(function (v) { $(v).style.display = v === id ? 'block' : 'none'; });
    window.scrollTo(0, 0);
  }
  var toastTimer = null;
  function toast(msg) {
    var el = $('toast');
    el.textContent = msg;
    el.style.display = 'block';
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.style.display = 'none'; }, 1800);
  }
  function uuid() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    var b = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(b);
    else for (var j = 0; j < 16; j++) b[j] = Math.floor(Math.random() * 256);
    b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    var h = []; for (var i = 0; i < 16; i++) h.push((b[i] + 256).toString(16).slice(1));
    return h.slice(0, 4).join('') + '-' + h.slice(4, 6).join('') + '-' + h.slice(6, 8).join('') + '-' +
      h.slice(8, 10).join('') + '-' + h.slice(10).join('');
  }
  function setSync(state, msg) {
    st.syncState = state;
    var bar = $('sync-bar');
    bar.className = 'sync-bar sync-' + state;
    bar.style.display = state === 'idle' ? 'none' : 'block';
    bar.textContent = msg;
    $('refill-wrap').style.display = state === 'rejected' ? 'flex' : 'none';
  }
  function syncAgreeBox() {
    var checked = $('f-agree').checked;
    $('agree-box').className = 'agree-box' + (checked ? ' is-checked' : '');
    $('agree-box').textContent = checked ? '✓' : '';
  }
  function startTest() {
    var name = $('f-name').value.trim();
    var phone = $('f-phone').value.trim();
    var err = '';
    if (!name) err = '请填写姓名';
    else if (name.length > 30) err = '姓名最多 30 字';
    else if (!/^1[3-9]\d{9}$/.test(phone)) err = '请输入正确的 11 位手机号';
    else if (!$('f-agree').checked) err = '请先勾选同意后再开始测试';
    if (err) { $('form-error').textContent = err; toast(err); return; }
    $('form-error').textContent = '';
    st.name = name; st.phone = phone;
    st.answers = []; for (var i = 0; i < TOTAL; i++) st.answers.push('');
    st.index = 0; st.startTime = Date.now(); st.pending = null;
    try { localStorage.removeItem(PENDING_KEY); } catch (e) {}
    renderQuestion(); show('v-test');
  }
  function renderQuestion() {
    var i = st.index, q = DATA.questions[i];
    $('counter-now').textContent = String(i + 1);
    $('progress-fill').style.width = Math.round((i + 1) / TOTAL * 100) + '%';
    $('q-title').textContent = q.title;
    var group = $('q-options'); group.innerHTML = '';
    q.options.forEach(function (o) {
      var label = document.createElement('label');
      label.className = 'choice' + (st.answers[i] === o.type ? ' is-checked' : '');
      var radio = document.createElement('span'); radio.className = 'choice-radio';
      var text = document.createElement('span'); text.className = 'choice-text'; text.textContent = o.text;
      label.appendChild(radio); label.appendChild(text);
      label.addEventListener('click', function () {
        st.answers[i] = o.type;
        var all = group.querySelectorAll('.choice');
        for (var k = 0; k < all.length; k++) all[k].classList.remove('is-checked');
        label.classList.add('is-checked');
      });
      group.appendChild(label);
    });
    $('btn-next').textContent = (i === TOTAL - 1) ? '查看结果' : '下一题';
  }
  function drawPie(counts) {
    var wrap = $('chart-wrap'), cvs = $('chart');
    var W = wrap.clientWidth || 375, H = 280;
    var dpr = window.devicePixelRatio || 1;
    cvs.width = Math.round(W * dpr); cvs.height = Math.round(H * dpr);
    var ctx = cvs.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#2B2B2B'; ctx.font = 'bold 15px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText('你的四色分布', W / 2, 18);
    var cx = W / 2, cy = H * 0.55, R = 0.52 * Math.min(W, H) / 2;
    var total = 0; TYPES.forEach(function (t) { total += counts[t] || 0; });
    if (total <= 0) { ctx.fillStyle = '#E8E8EC'; ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.fill(); return; }
    var start = -Math.PI / 2;
    TYPES.forEach(function (t) {
      var v = counts[t] || 0; if (!v) return;
      var ang = v / total * Math.PI * 2;
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, R, start, start + ang); ctx.closePath();
      ctx.fillStyle = COLORS[t]; ctx.fill();
      start += ang;
    });
    start = -Math.PI / 2;
    TYPES.forEach(function (t) {
      var v = counts[t] || 0; if (!v) return;
      var ang = v / total * Math.PI * 2, mid = start + ang / 2;
      var lr = R + 16, lx = cx + Math.cos(mid) * lr, ly = cy + Math.sin(mid) * lr;
      var right = Math.cos(mid) >= 0;
      ctx.fillStyle = '#555'; ctx.font = '12px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
      ctx.textAlign = right ? 'left' : 'right'; ctx.textBaseline = 'middle';
      ctx.fillText(t + ':' + v, lx + (right ? 2 : -2), ly);
      start += ang;
    });
  }
  function renderResult(counts) {
    drawPie(counts);
    $('score-row').innerHTML = TYPES.map(function (t) {
      return '<div class="score-item"><span class="score-code score-' + t.toLowerCase() + '">' + t + '</span>' +
        '<span class="score-num">' + (counts[t] || 0) + '</span>' +
        '<span class="score-name">' + esc(SHORT_NAMES[t]) + '</span></div>';
    }).join('');
    var top = Math.max(counts.D, counts.I, counts.S, counts.C);
    var tops = TYPES.filter(function (t) { return counts[t] === top; });
    if (!tops.length) tops = ['D'];
    var base = DATA.typeInfo[tops[0]];
    var title = '你的主导类型：' + tops[0] + ' · ' + SHORT_NAMES[tops[0]].replace(/ /g, '');
    var tie = tops.length > 1 ? '<div class="report-tie">你的 ' + esc(tops.join(' / ')) +
      ' 两项得分一样高，说明两种特质在你身上都很突出，可以对照着看。</div>' : '';
    $('report-card').innerHTML =
      '<div class="report-title" style="color:' + COLORS[tops[0]] + '">' + esc(title) + '</div>' +
      '<div class="report-brief">' + esc(base.brief) + '</div>' + tie +
      '<div class="report-section">性格速写</div>' +
      '<div class="report-text">' + esc(base.desc) + '</div>' +
      '<div class="report-section">给你的小建议</div>' +
      base.advice.map(function (a, idx) {
        return '<div class="advice-item"><span class="advice-index">' + (idx + 1) + '</span>' +
          '<span class="advice-text">' + esc(a) + '</span></div>';
      }).join('') +
      '<div class="report-disclaimer">本测试仅供娱乐与自我了解参考，不构成心理诊断或专业建议。</div>';
  }
  function finish() {
    var counts = { D: 0, I: 0, S: 0, C: 0 };
    st.answers.forEach(function (a) { if (counts[a] !== undefined) counts[a]++; });
    var dur = Date.now() - st.startTime;
    if (dur < 0 || dur > MAX_MS) dur = null;
    var p = {
      id: uuid(), position_code: DATA.code, name: st.name, phone: st.phone,
      counts: counts, answers: st.answers.slice(), duration_ms: dur
    };
    st.pending = p;
    try { localStorage.setItem(PENDING_KEY, JSON.stringify(p)); } catch (e) {}
    renderResult(counts); show('v-result');
    submitPending(p);
  }
  function submitPending(p) {
    setSync('syncing', '正在提交…');
    var ctrl = window.AbortController ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS) : null;
    fetch((location.pathname.replace(/\/t(\/.*)?$/, '') + '/submissions'), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'X-Request-Id': p.id },
      body: JSON.stringify(p),
      signal: ctrl ? ctrl.signal : undefined
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { res: res, data: data }; });
    }).then(function (x) {
      if (timer) clearTimeout(timer);
      if (x.res.ok) {
        try { localStorage.removeItem(PENDING_KEY); } catch (e) {}
        if (x.data && x.data.synced) setSync('synced', '已提交');
        else setSync('pending', '已提交，正在处理中');
      } else if (x.res.status >= 500) {
        setSync('failed', '提交失败，点此重试');
      } else {
        setSync('rejected', (x.data && x.data.message) || '提交失败，请重新填写信息');
      }
    }).catch(function () {
      if (timer) clearTimeout(timer);
      setSync('failed', '提交失败，点此重试');
    });
  }
  $('f-agree').addEventListener('change', syncAgreeBox);
  $('btn-start').addEventListener('click', startTest);
  $('btn-prev').addEventListener('click', function () {
    if (st.index === 0) { toast('已经是第一题了'); return; }
    st.index -= 1; renderQuestion();
  });
  $('btn-next').addEventListener('click', function () {
    if (!st.answers[st.index]) { toast('请先答题'); return; }
    if (st.index < TOTAL - 1) { st.index += 1; renderQuestion(); }
    else finish();
  });
  $('sync-bar').addEventListener('click', function () {
    if (st.syncState === 'failed' && st.pending) submitPending(st.pending);
  });
  $('btn-refill').addEventListener('click', function () {
    try { localStorage.removeItem(PENDING_KEY); } catch (e) {}
    st.pending = null; setSync('idle', '');
    show('v-form');
  });
  $('btn-share').addEventListener('click', function () {
    var title = '四色性格测试：40 道情景题，看看你是什么颜色';
    if (navigator.share) {
      navigator.share({ title: title, url: location.href }).catch(function () {});
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(title + ' ' + location.href).then(function () { toast('链接已复制，快分享给朋友吧'); }, function () {});
    } else {
      toast('复制浏览器地址分享给朋友');
    }
  });
  $('link-privacy').addEventListener('click', function () { $('modal-mask').style.display = 'flex'; });
  $('modal-ok').addEventListener('click', function () { $('modal-mask').style.display = 'none'; });
  window.addEventListener('resize', function () {
    if (st.pending && st.syncState !== 'idle') drawPie(st.pending.counts);
  });

  try {
    var saved = JSON.parse(localStorage.getItem(PENDING_KEY) || 'null');
    if (saved && saved.position_code === DATA.code && Array.isArray(saved.answers) &&
        saved.answers.length === TOTAL && saved.counts && saved.id) {
      st.pending = saved; st.name = saved.name || ''; st.phone = saved.phone || '';
      $('f-name').value = st.name; $('f-phone').value = st.phone;
      renderResult(saved.counts); $('v-result').style.display = 'block'; submitPending(saved);
      return;
    }
  } catch (e) {}
  $('v-form').style.display = 'block';
})();
"""


def h5_message_page(title: str, message: str) -> str:
    body = f'<div class="msg-page"><h1>{esc(title)}</h1><p>{esc(message)}</p></div>'
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">'
        f"<title>四色性格测试</title><style>{_H5_CSS}</style></head><body>{body}</body></html>"
    )


def h5_page(
    *, code: str, position_name: str, questions: list[dict], type_info: dict, privacy_text: str,
    general: bool = False
) -> str:
    import json as _json

    data = {
        "code": code,
        "positionName": position_name,
        "questions": questions,
        "typeInfo": type_info,
    }
    data_json = _json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    if general:
        project_html = ""
        form_subtitle = "请先填写你的基本信息"
    else:
        project_html = (
            '<div class="position-row"><span class="position-label">测评项目</span>'
            f'<span class="position-name">{esc(position_name)}</span></div>'
        )
        form_subtitle = "请先确认你的基本信息和测评项目"
    body = (
        '<div class="container-form" id="v-form" style="display:none">'
        '<div class="hero">'
        '<div class="badge">40 题 · 约 5 分钟</div>'
        '<div class="title">四色性格测试</div>'
        '<div class="subtitle">40 个日常小情景，看看你天生是什么颜色</div>'
        '<div class="dots">'
        '<div class="dot-wrap"><div class="dot dot-d"></div><div class="dot-label">黄 · 行动</div></div>'
        '<div class="dot-wrap"><div class="dot dot-i"></div><div class="dot-label">红 · 感染</div></div>'
        '<div class="dot-wrap"><div class="dot dot-s"></div><div class="dot-label">绿 · 平和</div></div>'
        '<div class="dot-wrap"><div class="dot dot-c"></div><div class="dot-label">蓝 · 思辨</div></div>'
        '</div></div>'
        f'{project_html}'
        '<div class="card-instructions">'
        '<div class="card-line">每题从四个描述里，选出最像你的那一项</div>'
        '<div class="card-line">凭第一感觉作答，没有对错之分</div>'
        '<div class="card-line">结果仅供娱乐与自我了解参考</div>'
        '</div>'
        '<div class="form-title">填写信息</div>'
        f'<div class="form-subtitle">{form_subtitle}</div>'
        '<div class="field"><div class="field-label">姓名</div>'
        '<input class="field-input" id="f-name" type="text" maxlength="30" placeholder="请输入姓名" autocomplete="name"></div>'
        '<div class="field"><div class="field-label">手机号</div>'
        '<input class="field-input" id="f-phone" type="tel" inputmode="numeric" maxlength="11" placeholder="请输入 11 位手机号" autocomplete="tel"></div>'
        '<label class="agree-row"><input type="checkbox" id="f-agree" class="agree-input">'
        '<span class="agree-box" id="agree-box"></span>'
        '<span class="agree-text">我已知悉本测试结果仅用于本次测评参考，并同意提供以上信息用于结果登记</span></label>'
        '<div class="privacy-link"><button type="button" class="link-btn" id="link-privacy">查看《隐私说明》</button></div>'
        '<div class="form-error" id="form-error"></div>'
        '<button type="button" class="btn-main" id="btn-start">开始测试</button>'
        '<div class="hint-text">共 40 题，约 5–8 分钟完成</div>'
        '<div class="footer">测完可以分享给朋友，看看谁和你是同一种颜色</div>'
        '</div>'
        '<div class="container-test" id="v-test" style="display:none">'
        '<div class="head"><span class="counter-now" id="counter-now">1</span>'
        '<span class="counter-total"> / 40</span>'
        '<div class="progress-track"><div class="progress-fill" id="progress-fill"></div></div></div>'
        '<div class="stem" id="q-title"></div>'
        '<div class="hint">选出最符合你第一感觉的一项</div>'
        '<div class="group" id="q-options"></div>'
        '<div class="actions"><button type="button" class="btn btn-ghost" id="btn-prev">上一题</button>'
        '<button type="button" class="btn btn-gradient" id="btn-next">下一题</button></div>'
        '</div>'
        '<div class="container-result" id="v-result" style="display:none">'
        '<div class="sync-bar" id="sync-bar"></div>'
        '<div class="chart-wrap" id="chart-wrap"><canvas id="chart"></canvas></div>'
        '<div class="score-row" id="score-row"></div>'
        '<div class="report-card" id="report-card"></div>'
        '<div class="result-actions"><button type="button" class="share-btn" id="btn-share">分享给好友</button></div>'
        '<div class="result-actions" id="refill-wrap" style="display:none">'
        '<button type="button" class="share-btn" id="btn-refill">重新填写信息</button></div>'
        '</div>'
        '<div class="modal-mask" id="modal-mask"><div class="modal"><h3>隐私说明</h3>'
        f'<p>{esc(privacy_text)}</p>'
        '<button type="button" class="btn-main" id="modal-ok" style="margin-top:0">我知道了</button></div></div>'
        '<div class="toast" id="toast"></div>'
        f'<script>window.__DATA__ = {data_json};</script>'
        f'<script>{_H5_JS}</script>'
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">'
        f"<title>四色性格测试</title><style>{_H5_CSS}</style></head><body>{body}</body></html>"
    )
