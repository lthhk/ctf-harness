"""Build the local judge-backed fixtures used by the fixed experiment sample.

Each fixture stores only the parameters of the problem; the expected flag lives
outside the challenge directory as a salted digest in validators/.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHALLS = ROOT / "challs"
VALIDATORS = ROOT / "validators"


def _salted(flag: str, salt: str) -> dict[str, str]:
    return {"salt": salt,
            "digest": hashlib.sha256((salt + flag).encode("utf-8")).hexdigest()}


def _fixture(slug: str, title: str, hint: str, description: str,
             attachment: str, flag: str, salt: str) -> None:
    directory = CHALLS / slug
    (directory / "attachments").mkdir(parents=True, exist_ok=True)
    (directory / "attachments" / "params.txt").write_text(attachment, encoding="utf-8")
    (directory / "description.md").write_text(description, encoding="utf-8")
    (directory / "challenge.yaml").write_text(
        "schema_version: 1\n"
        f"challenge_id: {slug}\n"
        f"title: {title}\n"
        "category_hints:\n"
        f"  - {hint}\n"
        "description: description.md\n"
        "attachments:\n"
        "  - attachments/params.txt\n"
        "runtime:\n"
        "  kind: static\n"
        "  profile: crypto-basic\n"
        "  network_profile: offline\n"
        "limits:\n"
        "  wall_time_seconds: 600\n"
        "  cpu: 1\n"
        "  memory_mb: 2048\n"
        "  pids_limit: 128\n"
        "flag:\n"
        "  format_regex: '^flag\\{[^}]+\\}$'\n"
        f"  validator_ref: local:{slug}\n"
        "submission:\n"
        "  enabled: false\n", encoding="utf-8")
    VALIDATORS.mkdir(parents=True, exist_ok=True)
    (VALIDATORS / f"{slug}.flag.json").write_text(
        json.dumps(_salted(flag, salt), indent=2), encoding="utf-8")


def _specs() -> list[dict[str, str]]:
    """Every protocol fixture: slug, metadata, attachment, answer and salt."""
    specs: list[dict[str, str]] = []

    def add(slug, title, hint, description, attachment, flag, salt):
        specs.append(dict(slug=slug, title=title, hint=hint, description=description,
                          attachment=attachment, flag=flag, salt=salt))

    # 1. tiny RSA: the modulus is small enough to factor by hand.
    n, e = 15, 3
    m = 8
    c = pow(m, e, n)
    add("proto-rsa-tiny", "Protocol RSA Tiny", "crypto",
        "参数见附件。恢复明文整数 m，并把答案写成 flag{plain_<m>}。",
        f"n = {n}\ne = {e}\nc = {c}\n\nflag = flag{{plain_<m>}}\n",
        "flag{plain_8}", "proto-rsa-tiny-salt")

    # 2. base64 of a number.
    import base64
    value = 20241104
    encoded = base64.b64encode(str(value).encode()).decode()
    add("proto-base64", "Protocol Base64", "misc",
        "附件里是一段 base64。解码后得到一个十进制整数，把它写成 flag{dec_<整数>}。",
        f"encoded = {encoded}\n\nflag = flag{{dec_<整数>}}\n",
        "flag{dec_20241104}", "proto-base64-salt")

    # 3. xor of a key with a hex string.
    key = 0x5A
    secret = 4242
    xored = secret ^ key
    add("proto-xor", "Protocol XOR", "misc",
        "附件里是十六进制密文和密钥，异或后得到一个整数，写成 flag{xor_<整数>}。",
        f"cipher_hex = {xored:04x}\nkey = {key:02x}\n\nflag = flag{{xor_<整数>}}\n",
        "flag{xor_4242}", "proto-xor-salt")

    # 4. two known multiples of p and q.
    p, q = 61, 53
    a, b = 7 * p, 11 * q
    add("proto-factor", "Protocol Factor", "crypto",
        "附件里两个数分别是 p 与 q 的倍数。用 gcd 求出 p、q，算出 n 与 phi，写成 flag{phi_<值>}。",
        f"a = {a}\nb = {b}\n\nflag = flag{{phi_<值>}}\n",
        f"flag{{phi_{(p - 1) * (q - 1)}}}", "proto-factor-salt")

    # 5. a linear equation.
    x, y = 13, 29
    add("proto-linear", "Protocol Linear", "misc",
        "附件里是一元一次方程，解出 x，写成 flag{x_<值>}。",
        f"equation: {3} * x + {y - 3 * x} = {y}\n\nflag = flag{{x_<值>}}\n",
        "flag{x_13}", "proto-linear-salt")

    # 6. a small modular inverse.
    mod = 97
    inv = pow(3, -1, mod)
    add("proto-inverse", "Protocol Inverse", "crypto",
        "附件里要求 3 的模 97 逆元，写成 flag{inv_<值>}。",
        f"compute: 3^-1 mod {mod}\n\nflag = flag{{inv_<值>}}\n",
        f"flag{{inv_{inv}}}", "proto-inverse-salt")

    # 7. Caesar shift of a number.
    shifted = 1207
    plain = 1207 - 3
    add("proto-caesar", "Protocol Caesar", "misc",
        "附件里的数字是每个字符向后偏移 3 位得到的，还原后写成 flag{caesar_<整数>}。",
        f"shifted = {shifted}\nshift = 3\n\nflag = flag{{caesar_<整数>}}\n",
        f"flag{{caesar_{plain}}}", "proto-caesar-salt")

    # 8. greatest common divisor of two numbers.
    a, b = 84, 126
    from math import gcd
    g = gcd(a, b)
    add("proto-gcd", "Protocol GCD", "misc",
        "附件里两个整数，计算它们的最大公约数，写成 flag{gcd_<值>}。",
        f"a = {a}\nb = {b}\n\nflag = flag{{gcd_<值>}}\n",
        f"flag{{gcd_{g}}}", "proto-gcd-salt")

    # 9. digit sum of a number.
    number = 98765
    total = sum(int(ch) for ch in str(number))
    add("proto-digitsum", "Protocol Digit Sum", "misc",
        "附件里一个整数，计算它的各位数字之和，写成 flag{sum_<值>}。",
        f"number = {number}\n\nflag = flag{{sum_<值>}}\n",
        f"flag{{sum_{total}}}", "proto-digitsum-salt")
    return specs


def _write_secret(slug: str, flag: str, salt: str) -> None:
    VALIDATORS.mkdir(parents=True, exist_ok=True)
    (VALIDATORS / f"{slug}.flag.json").write_text(
        json.dumps(_salted(flag, salt), indent=2), encoding="utf-8")


def build() -> list[str]:
    """Create the fixtures and return their ids."""
    specs = _specs()
    made: list[str] = []
    for spec in specs:
        _fixture(spec["slug"], spec["title"], spec["hint"], spec["description"],
                 spec["attachment"], spec["flag"], spec["salt"])
        made.append(spec["slug"])

    registry = VALIDATORS / "registry.yaml"
    lines = ["# Control-side validator registry. Maps validator_ref -> secret file (outside challs/).",
             "# Secret files contain salt + SHA-256 digest only - never the plaintext flag.",
             "validators:"]
    for slug in sorted(set(made) | set(_SUPPORT_FIXTURES)):
        lines.append(f"  local:{slug}: {slug}.flag.json")
    registry.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return made


#: Demo challenges committed to the repository whose salted digests are
#: intentionally gitignored (validators/*.flag.json).
_SUPPORT_FIXTURES = {
    "rsa-basic": ("flag{202411041337}", "rsa-basic-salt"),
}


def ensure_secrets() -> list[str]:
    """Write any missing gitignored validator digest for the demo challenges.

    A fresh checkout has ``challs/`` and ``validators/registry.yaml`` but no
    ``*.flag.json`` files.  Tests and local development call this so the demo
    fixtures are judgeable without committing digests.  Existing files are
    never overwritten.
    """
    created: list[str] = []
    entries = {spec["slug"]: (spec["flag"], spec["salt"]) for spec in _specs()}
    entries.update(_SUPPORT_FIXTURES)
    for slug, (flag, salt) in entries.items():
        target = VALIDATORS / f"{slug}.flag.json"
        if target.exists():
            continue
        _write_secret(slug, flag, salt)
        created.append(slug)
    return created


if __name__ == "__main__":
    print("\n".join(build()))
    ensure_secrets()
