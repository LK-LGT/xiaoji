"""从本机 backend/.env 生成生产用 deploy/.env.prod。

只搬运「必须与飞书后台一致」的凭证和少量行为开关；
密钥类（AUTH_TOKEN_SECRET / AGENT_SHARED_SECRET / POSTGRES_PASSWORD /
FEISHU_OAUTH_STATE_SECRET）全部在本机重新生成，不复用开发环境。

用法（在服务器上，源文件用完即删）：

    python3 build_prod_env.py --source /tmp/perf-src.env \
        --out deploy/.env.prod --domain perf.xiyoulab.top \
        --acme-email admin@xiyoulab.top

输出里不会打印任何密钥值，只打印写入的键名。
"""

from __future__ import annotations

import argparse
import base64
import secrets
from pathlib import Path

#: 从开发环境原样搬运的键（飞书应用凭证与协议参数）。
COPY_KEYS = (
    "FEISHU_APP_ID",
    "FEISHU_APP_SECRET",
    "FEISHU_TENANT_ID",
    "FEISHU_ENCRYPT_KEY",
    "FEISHU_APPROVAL_WEBHOOK_TOKEN",
    "FEISHU_BOT_EVENT_TOKEN",
    "FEISHU_BOT_ENABLED",
    "FEISHU_BOT_SESSION_TTL_MINUTES",
    "FEISHU_OAUTH_SCOPES",
    "FEISHU_OAUTH_STATE_TTL_SECONDS",
)

#: 生产首启刻意关闭的开关：组织汇报线待 HR 修正、通知不发真人。
FORCED_OFF = (
    "NOTIFICATION_ENABLED",
    "FEISHU_SYNC_ENABLED",
    "FEISHU_DAILY_PUSH_ENABLED",
)


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--acme-email", required=True)
    args = parser.parse_args()

    source = parse_env(Path(args.source))
    domain = args.domain.strip()

    lines = [
        "# 由 scripts/build_prod_env.py 生成，不要提交到 git。",
        f"APP_DOMAIN={domain}",
        f"ACME_EMAIL={args.acme_email.strip()}",
        "",
        f"POSTGRES_PASSWORD={secrets.token_hex(32)}",
        "",
        f"AUTH_TOKEN_SECRET={_b64()}",
        "SECURE_AUTH=true",
        "PASSWORD_LOGIN_ENABLED=false",
        "TEST_USERS_ENABLED=false",
        "AUTO_CREATE_TABLES=false",
        "",
        f"AGENT_SHARED_SECRET={_b64()}",
        "MODEL_MODE=RULE_ONLY",
        "MODEL_NAME=default",
        "RATING_POLICY=balanced",
        "AGENT_MODEL_API_KEY=",
        "AGENT_MODEL_BASE_URL=",
        "AGENT_MODEL_TIMEOUT_SECONDS=60",
        "",
        "# ── 飞书应用凭证（从开发环境搬运）──",
    ]
    missing = []
    for key in COPY_KEYS:
        value = source.get(key, "")
        if not value and key in ("FEISHU_APP_ID", "FEISHU_APP_SECRET"):
            missing.append(key)
        lines.append(f"{key}={value}")
    lines += [
        "",
        f"FEISHU_OAUTH_REDIRECT_URIS=https://{domain}/feishu/callback",
        f"FEISHU_OAUTH_STATE_SECRET={_b64()}",
        "",
        "# ── 首启关闭（等组织汇报线修正 / 业务确认后再开）──",
    ]
    lines += [f"{key}=false" for key in FORCED_OFF]
    lines.append("")

    out = Path(args.out)
    out.write_text("\n".join(lines), encoding="utf-8")
    out.chmod(0o600)

    written = [line.split("=", 1)[0] for line in lines if "=" in line and not line.startswith("#")]
    print(f"写入 {out}（{out.stat().st_size} 字节），键：{', '.join(written)}")
    if missing:
        print(f"⚠️ 源文件缺少：{', '.join(missing)}（飞书登录会不可用）")
        return 2
    return 0


def _b64() -> str:
    return base64.b64encode(secrets.token_bytes(48)).decode()


if __name__ == "__main__":
    raise SystemExit(main())
