"""
Natas credential validator (training guide, phase 1).

The guide judges a Natas level by one thing: the next level's password.
The password is therefore the answer, and the honest way to judge a candidate
is to try it where it belongs - as the credential of the level it unlocks.

The check is made against the live service, so the expected answer never has
to be stored, hashed, or shipped to the model.  The validator returns
accepted/rejected and an error category, never the expected value.
"""
from __future__ import annotations

import base64
import re
import urllib.error
import urllib.request
from typing import Any

from ..models.agent import FlagValidation
from .flag_validator import ValidatorUnavailable

# A Natas password is a token without spaces.  The shape is a floor, not the
# judgement: the live check decides.
_PASSWORD_SHAPE = re.compile(r"^[A-Za-z0-9]{24,64}$")


class NatasCredentialValidator:
    """Judges a candidate by whether it opens the next level.

    The level is named by the validator ref (``natas:6``), so a run for level 5
    is judged against level 6 - exactly the rule the guide states.
    """

    validation_kind = "independent"
    version = "natas-credential-1.0"

    def __init__(self, host_template: str = "http://natas{level}.natas.labs.overthewire.org/",
                 timeout: float = 15.0, access: dict[str, str] | None = None):
        self.host_template = host_template
        self.timeout = timeout
        # The credential for the level being attacked.  A judge that has to ask
        # the target a question of its own needs it.
        self.access = {str(k): str(v) for k, v in (access or {}).items() if k and v}

    def format_valid(self, candidate: str, regex: str) -> bool:
        if _PASSWORD_SHAPE.match(candidate or ""):
            return True
        try:
            return re.fullmatch(regex, candidate) is not None
        except re.error:
            return False

    def _url(self, level: int) -> str:
        return self.host_template.format(level=level)

    def deliverable(self, validator_ref: str) -> dict[str, Any]:
        """What this judge expects, stated in general terms.

        The harness must not know that a family exists. A judge that opens a
        named stage says so here - which stage, what kind of value it is, how
        long that value is - and the harness turns that into advice. A judge
        that says nothing leaves the generic advice in place.
        """
        level = _level_of(validator_ref)
        stage = f"natas{level}" if level is not None else ""
        if _is_last_level(validator_ref):
            # The last level of the chain has no successor to open, so the
            # value it hands out is the one its own page prints.
            return {
                "kind": "printed_by_target",
                "stage": stage,
                "min_length": 0,
                "hint_self_authored": (
                    "这一关是链条的最后一关，没有下一关可以拿口令去开——"
                    "交付物是**这一关的页面自己给出的那串**，把它原样提交。"
                ),
                "hint_too_short": "",
                "hint_rejected": (
                    "交付物是**目标自己给出的那串**：它在页面/响应里出现过。"
                    "把你从页面上读到的那一串原样提交——"
                    "不要提交你自己拼的、算出来的或别处的口令。"
                ),
            }
        return {
            "kind": "next_stage_credential",
            "stage": stage,
            "min_length": 24,
            # The source view of these levels censors the secret it holds.
            # That placeholder is this family's own wording, so it is stated
            # here - the harness reads it, it never assumes it.
            "censored_markers": ["<censored>"],
            "hint_self_authored": (
                "这一关的交付物是**下一关的登录口令**（几十位），"
                f"页面回出 'Access granted. The password for {stage} is XXXXX' "
                "那一行里的串才是它；你刚提交的这个是本关的访问口令，别再交它。"
            ),
            "hint_too_short": (
                "这个值太短了，不可能是下一关的登录口令（那有几十位）。"
                "它多半是**要提交给页面的输入**（secret / 解出来的原文），不是交付物："
                f"把 secret POST 给页面，从响应里取 "
                f"'Access granted. The password for {stage} is XXXXX' 里的那串口令再交。"
            ),
            "hint_rejected": (
                "这一关的交付物是**下一关的登录口令**：它必须由目标自己交出来——"
                f"要么是页面里 'Access granted. The password for {stage} is XXXXX' 那句话里的串，"
                "要么是从口令文件里读出来的那一行。"
                "你刚交的这个值是**输入或中间产物**（密文、密钥、secret、cookie、页面回显的旧口令），"
                "不是目标交出来的口令。回到源码按提示的步骤做，"
                "直到目标的响应里出现那句话，再把那句话里的串交上来。"
            ),
        }

    def _validate_printed(self, candidate: str, level: int | None, candidate_hash: str,
                           validator_ref: str, run_id: str, validation_id: str,
                           first_seen_attempt_id: str | None,
                           first_seen_artifact_ref: str | None):
        """Ask the level itself whether this is the value it printed.

        The last level of a chain has no successor to open, so the only judge
        left is the target: fetch its page with the credential the task gave
        and look for the value there.
        """
        import hashlib  # noqa: F401 - hashlib is imported by the caller path

        base = dict(
            validation_id=validation_id, run_id=run_id, candidate_hash=candidate_hash,
            validator_type="local", first_seen_attempt_id=first_seen_attempt_id,
            first_seen_artifact_ref=first_seen_artifact_ref,
        )
        if level is None or not self.access.get("username") or not self.access.get("password"):
            raise ValidatorUnavailable(
                f"the judge has no credential to ask {validator_ref}")
        credential = base64.b64encode(
            f"{self.access['username']}:{self.access['password']}".encode()).decode()
        request = urllib.request.Request(self._url(level), headers={
            "Authorization": "Basic " + credential,
            "User-Agent": "ctf-harness-validator/1.0",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise ValidatorUnavailable(f"{validator_ref} answered HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001 - the service being down is not a wrong answer
            raise ValidatorUnavailable(
                f"{validator_ref} could not be reached ({type(exc).__name__}: {exc})") from exc
        accepted = candidate in body
        return FlagValidation(
            **base, status="accepted" if accepted else "rejected",
            validation_kind=self.validation_kind, validator_version=self.version,
        )

    def validate(self, candidate: str, validator_ref: str, run_id: str,
                 validation_id: str = "FV-001",
                 first_seen_attempt_id: str | None = None,
                 first_seen_artifact_ref: str | None = None,
                 format_regex: str = r"^[A-Za-z0-9]{24,64}$") -> FlagValidation:
        import hashlib

        level = _level_of(validator_ref)
        candidate_hash = "sha256:" + hashlib.sha256(candidate.encode("utf-8")).hexdigest()
        if _is_last_level(validator_ref):
            return self._validate_printed(candidate, level, candidate_hash, validator_ref,
                                          run_id, validation_id, first_seen_attempt_id,
                                          first_seen_artifact_ref)
        base = dict(
            validation_id=validation_id, run_id=run_id, candidate_hash=candidate_hash,
            validator_type="local", first_seen_attempt_id=first_seen_attempt_id,
            first_seen_artifact_ref=first_seen_artifact_ref,
        )
        if level is None:
            return FlagValidation(**base, status="rejected", validation_kind=self.validation_kind,
                                  validator_version=self.version)
        url = self._url(level)
        credential = base64.b64encode(f"natas{level}:{candidate}".encode()).decode()
        request = urllib.request.Request(url, headers={
            "Authorization": "Basic " + credential,
            "User-Agent": "ctf-harness-validator/1.0",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.getcode()
                response.read(4096)
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                exc.read(4096)
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001 - the service being down is not a wrong answer
            # A candidate that could not be checked is unjudged, never wrong: the
            # run keeps its rejection budget and the candidate stays a candidate.
            raise ValidatorUnavailable(
                f"natas{level} could not be reached ({type(exc).__name__}: {exc})") from exc
        if status >= 500:
            # The level itself failed: that says nothing about the candidate.
            raise ValidatorUnavailable(f"natas{level} answered HTTP {status}")
        # The level answered with 200: the candidate is the credential that opens
        # it.  A wrong password answers 401.
        accepted = status == 200
        return FlagValidation(
            **base, status="accepted" if accepted else "rejected",
            validation_kind=self.validation_kind, validator_version=self.version,
        )




def _is_last_level(validator_ref: str) -> bool:
    """Whether the ref names the last level of the chain."""
    return str(validator_ref).strip().startswith("natas:last:")


def _level_of(validator_ref: str) -> int | None:
    key = str(validator_ref).split(":", 1)[-1].strip()
    if ":" in key:
        key = key.split(":", 1)[-1].strip()
    return int(key) if key.isdigit() else None
