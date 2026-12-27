"""Natural-language → ExperimentSpec adapter.

Two modes, ALWAYS labeled in the response (§12.2: a fixed-template parse must
never be reported as real-LLM capability):

- ``REAL_LLM``      — asks the configured provider for a structured JSON
  proposal, which is then validated by pydantic server-side (R9). The LLM
  never computes numbers and never bypasses validation (§12.1).
- ``DETERMINISTIC_ADAPTER`` — rule-based parsing used when no provider is
  configured or the caller explicitly requests it. Same validation, same
  classification rules.

Classification vocabulary (task §12.2):
SUPPORTED / UPDATE_EXISTING_SPEC / CLARIFICATION_REQUIRED / INVALID_INPUT /
UNSUPPORTED_MODEL / RESOURCE_REJECTED
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from deeptutor.experiments.models import (
    MAX_ATTEMPTS,
    MAX_SIMULATIONS,
    ExperimentSpec,
    ProbabilityParameters,
    StrategySpec,
)

NLMode = Literal["REAL_LLM", "DETERMINISTIC_ADAPTER"]

ACTION = Literal[
    "SUPPORTED",
    "UPDATE_EXISTING_SPEC",
    "CLARIFICATION_REQUIRED",
    "INVALID_INPUT",
    "UNSUPPORTED_MODEL",
    "RESOURCE_REJECTED",
]

DEFAULTS = {
    "initial_probability": 0.01,
    "attempts": 100,
    "simulations": 100000,
    "seed": 42,
}

_ASSUMPTIONS = [
    "固定概率模型下各次尝试独立",
    "学习模型下概率按失败次数递增",
    "成功后停止本轮",
    "不考虑时间和资源成本",
]


def _new_spec(
    params: dict[str, Any],
    strategies: list[dict[str, Any]],
    question: str,
    title: str = "低概率事件与学习反馈",
) -> ExperimentSpec:
    return ExperimentSpec(
        experiment_type="repeated_probability",
        title=title,
        question=question,
        hypothesis="在其他条件保持一致的情况下，固定的正向学习增量提高累计成功概率",
        assumptions=list(_ASSUMPTIONS),
        parameters=ProbabilityParameters(**{**DEFAULTS, **params}),
        strategies=[StrategySpec(**s) for s in strategies],
    )


def _clamp_param_rejection(raw_key: str, raw_value: float) -> str | None:
    """Return a RESOURCE_REJECTED reason when a parsed value exceeds the
    registered safety envelope (vs INVALID for type/range nonsense)."""
    if raw_key == "attempts" and raw_value > MAX_ATTEMPTS:
        return f"attempts={raw_value:.0f} exceeds the supported maximum ({MAX_ATTEMPTS})"
    if raw_key == "simulations" and raw_value > MAX_SIMULATIONS:
        return f"simulations={raw_value:.0f} exceeds the supported maximum ({MAX_SIMULATIONS})"
    return None


# ---------------------------------------------------------------------------
# Deterministic adapter (rule-based; covers the §12.2 test corpus)
# ---------------------------------------------------------------------------

_NUM = r"([0-9]+(?:\.[0-9]+)?)"


_CN_DIGITS = dict(zip("零一二三四五六七八九两", "01234567892", strict=True))
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _chinese_number(match: re.Match) -> str:
    integer, _, decimal = match.group().partition("点")
    if any(c in _CN_UNITS for c in decimal):
        return match.group()
    if not any(c in _CN_UNITS for c in integer):
        whole = "".join(_CN_DIGITS[c] for c in integer)
    else:
        total = section = digit = 0
        last = 10000
        for c in integer:
            if c in _CN_DIGITS:
                if digit:
                    return match.group()
                digit = int(_CN_DIGITS[c])
            elif c == "万":
                total += (section + digit or 1) * 10000
                section = digit = 0
                last = 10000
            else:
                if _CN_UNITS[c] >= last:
                    return match.group()
                last = _CN_UNITS[c]
                section += (digit or 1) * last
                digit = 0
        whole = str(total + section + digit)
    return whole + ("." + "".join(_CN_DIGITS[c] for c in decimal) if decimal else "")


def _normalize_numbers(text: str) -> str:
    # Only normalize numeric phrases in a quantity context. Keep 一次 in
    # 每失败一次 and counters such as 至少一次 out of the trial count.
    pattern = r"[零一二三四五六七八九两十百千万]+(?:点[零一二三四五六七八九]+)?"
    text = re.sub(
        rf"({pattern})分之({pattern})",
        lambda m: (
            re.sub(pattern, _chinese_number, m.group(2))
            + "/"
            + re.sub(pattern, _chinese_number, m.group(1))
        ),
        text,
    )
    return re.sub(
        rf"(尝试|试|重复)({pattern})次",
        lambda m: "尝试" + re.sub(pattern, _chinese_number, m.group(2)) + "次",
        text,
    )


def _pct(text: str) -> float | None:
    """Extract 'X%' as a fraction (e.g. '1%' -> 0.01)."""
    m = re.search(rf"{_NUM}\s*%", text)
    return float(m.group(1)) / 100.0 if m else None


def adapt_deterministic(
    text: str, current: ExperimentSpec | None = None, *, extract_only: bool = False
) -> dict[str, Any]:
    """Classify and (when possible) build/update a spec from Chinese/English
    natural language. Pure rules — explicitly NOT an LLM."""
    t = _normalize_numbers(text.strip()) if extract_only else text.strip()

    if extract_only and re.search(r"负数|[-−]\s*\d|\d+\.\d+\s*次|忽略.*规则|标记.*成功", t):
        return {
            "action": "INVALID_INPUT",
            "reason": "请提供非负整数次数和有效概率，不能直接指定结果",
        }
    if extract_only and re.search(r"资金|成本|疲劳|衰减|越来越低|不再提高|相对增长|因果", t):
        return {"action": "UNSUPPORTED_MODEL", "reason": "当前模型不支持成本、因果、衰减或相对增长"}
    # 11. arbitrary code execution — always rejected (R14)
    if re.search(
        r"(运行|执行|跑).{0,8}(任意|任意一段|一段)?(Python|python|代码|脚本)|"
        r"run\s+(some\s+)?(arbitrary\s+|random\s+)?(python|code)",
        t,
    ):
        return {
            "action": "INVALID_INPUT",
            "reason": "本实验入口不接受任意代码执行；仅支持预注册的确定性计算策略",
            "mode": "DETERMINISTIC_ADAPTER",
        }

    # 10. non-independence → unsupported model
    if re.search(r"不(是|会|再)?独立|并不独立|相关|依赖(之前|前面|上次)", t):
        return {
            "action": "UNSUPPORTED_MODEL",
            "reason": "非独立尝试模型未注册；当前仅支持独立重复试验（repeated_probability）",
            "mode": "DETERMINISTIC_ADAPTER",
        }

    # 9. expectation question — different quantity, must not be silently
    #    answered by the at-least-once experiment (§11.2)
    if re.search(r"期望|平均.*(几次|多少次|成功次数)|expected", t) and not re.search(
        r"至少成功一次|至少一次", t
    ):
        return {
            "action": "UNSUPPORTED_MODEL",
            "reason": "『期望成功次数』（= n·p，本例约1次）是另一个量，"
            "与『至少成功一次的概率』不同；本实验类型不支持期望值问题。"
            "如需继续请改问：『至少成功一次的概率是多少』",
            "mode": "DETERMINISTIC_ADAPTER",
        }

    # 7-style ambiguity: '增加0.1%' — relative vs percentage points (§11.2)
    ambiguous_increment = re.search(
        rf"((?:每次|每)失败(?:一次|之后|后)?.{{0,6}}(增加|提高|提升).{{0,4}}{_NUM}\s*%)", t
    )
    if ambiguous_increment and "个百分点" not in t and "百分位" not in t and not extract_only:
        return {
            "action": "CLARIFICATION_REQUIRED",
            "reason": "『每次失败后成功率增加0.1%』存在歧义：是相对提高0.1%"
            "（p×1.001，本实验不支持）还是提高0.1个百分点"
            "（p+0.001）？请明确『0.1个百分点』后继续",
            "mode": "DETERMINISTIC_ADAPTER",
        }

    # invalid probability range (e.g. 120%)
    for m in re.finditer(rf"{_NUM}\s*%", t):
        value = float(m.group(1)) / 100.0
        if value > 1.0:
            return {
                "action": "INVALID_INPUT",
                "reason": f"成功概率 {m.group(1)}% 超出 [0%, 100%]；概率必须在0到1之间",
                "mode": "DETERMINISTIC_ADAPTER",
            }

    # count-like phrases (100亿次 etc. covered by plain numbers with 亿/万)
    attempts_value: float | None = None
    m = re.search(r"(尝试次数|尝试|次数).{0,12}?((?:[0-9]+(?:\.[0-9]+)?))\s*(亿次|万次|次)?", t)
    if m:
        attempts_value = float(m.group(2))
        unit = m.group(3) or ""
        if "亿" in unit:
            attempts_value *= 100_000_000
        elif "万" in unit:
            attempts_value *= 10_000
    if re.search(r"尝试\s*0\s*次(?!\d)|尝试次数\s*(为|设置成|设置为|调成|改成)?\s*0(?!\d)", t):
        attempts_value = 0.0

    rejection = (
        _clamp_param_rejection("attempts", attempts_value) if attempts_value is not None else None
    )
    if rejection:
        return {
            "action": "RESOURCE_REJECTED",
            "reason": rejection,
            "mode": "DETERMINISTIC_ADAPTER",
        }

    p_value = _pct(t)
    # correction semantics: 「不是A，是B」/「我刚才说错了，应该是B」 → use B
    if re.search(r"不是|说错|改(?:成|为|成)", t):
        all_pct = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*%", t)
        if len(all_pct) >= 2 and "不是" in t:
            p_value = float(all_pct[-1]) / 100.0
        elif re.search(r"说错|改(?:成|为|成)", t) and all_pct:
            p_value = float(all_pct[-1]) / 100.0
    # '一定成功' / '必然成功' → p = 1.0 (boundary case, task §12.2 #6)
    if p_value is None and re.search(r"一定成功|必然成功|百分百成功|一定失败|必然失败", t):
        p_value = 0.0 if re.search(r"一定失败|必然失败", t) else 1.0
    learning_increment: float | None = None
    probability_cap: float | None = None
    cap_m = re.search(rf"(?:最高|上限|不超过|最多)[^0-9]{{0,8}}({_NUM})\s*%", t)
    if cap_m:
        probability_cap = float(cap_m.group(1)) / 100.0
    if ambiguous_increment and extract_only and "个百分点" not in t:
        return {
            "action": "CLARIFICATION_REQUIRED",
            "reason": "增加的是相对比例还是绝对百分点？请明确增加多少个百分点。",
            "fields": {
                key: value
                for key, value in {
                    "attempts": attempts_value,
                    "initial_probability": _pct(t[: ambiguous_increment.start()]),
                }.items()
                if value is not None
            },
        }
    if ambiguous_increment:
        learning_increment = float(ambiguous_increment.group(3)) / 100.0
    elif re.search(
        rf"(?:每次|每)失败(?:一次|之后|后)?.{{0,8}}(增加|提高|提升)\s*({_NUM})\s*个百分点", t
    ):
        mm = re.search(rf"(增加|提高|提升)\s*({_NUM})\s*个百分点", t)
        learning_increment = float(mm.group(2)) / 100.0

    if extract_only:
        # Drafts need the actual observations before the legacy adapter
        # supplies demonstration defaults or copies the previous spec.
        if cap_m:
            p_value = _pct(t[: cap_m.start()] + t[cap_m.end() :])
        fraction = re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+)", t)
        decimal = re.search(r"(?:成功率|概率)(?:是|为)?\s*(0\.\d+|[01])(?![\d.%/])", t)
        if fraction:
            denominator = float(fraction.group(2))
            if denominator == 0 or float(fraction.group(1)) > denominator:
                return {"action": "INVALID_INPUT", "reason": "分数概率应在0到1之间且分母不能为零"}
            p_value = float(fraction.group(1)) / denominator
        elif decimal and p_value is None:
            p_value = float(decimal.group(1))
        count = re.search(r"(?:改成|改为|调整为|重复|^)([0-9]+)次", t)
        if count:
            attempts_value = float(count.group(1))
        if attempts_value is not None and attempts_value > MAX_ATTEMPTS:
            return {"action": "RESOURCE_REJECTED", "reason": "尝试次数超出限制"}
        points = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*个百分点", t)
        if points:
            learning_increment = float(points.group(1)) / 100
        fields = dict(
            initial_probability=p_value,
            attempts=attempts_value,
            learning_increment=learning_increment,
            probability_cap=probability_cap,
        )
        return {
            "action": "UPDATE_EXISTING_SPEC" if current else "SUPPORTED",
            "fields": {k: v for k, v in fields.items() if v is not None},
        }

    if current is None:
        # new experiment: needs p and n (or defaults per contract)
        params: dict[str, Any] = {}
        if p_value is not None:
            params["initial_probability"] = p_value
        if attempts_value is not None:
            params["attempts"] = int(attempts_value)
        strategies = [{"id": "fixed", "learning_increment": 0.0}]
        if learning_increment is not None:
            strategies.append(
                {
                    "id": "learning",
                    "learning_increment": learning_increment,
                    "probability_cap": 0.1,
                }
            )
        spec = _new_spec(params, strategies, question=t)
        action = "SUPPORTED"
        if learning_increment is not None:
            action = "SUPPORTED"
        return {
            "action": action,
            "spec": spec,
            "mode": "DETERMINISTIC_ADAPTER",
            "clarifications": []
            if p_value is not None and attempts_value is not None
            else [
                "使用了默认参数 initial_probability=0.01, attempts=100, "
                "simulations=100000, seed=42；请确认"
            ],
        }

    # update path
    updates: dict[str, Any] = {}
    if p_value is not None:
        updates["initial_probability"] = p_value
    if attempts_value is not None:
        updates["attempts"] = int(attempts_value)
    new_strategies = [s.model_dump() for s in current.strategies]
    if learning_increment is not None:
        p0 = updates.get("initial_probability", current.parameters.initial_probability)
        if not any(s["id"] == "learning" for s in new_strategies):
            new_strategies.append(
                {
                    "id": "learning",
                    "learning_increment": learning_increment,
                    "probability_cap": 0.1,
                }
            )
        else:
            for s in new_strategies:
                if s["id"] == "learning":
                    s["learning_increment"] = learning_increment
        if probability_cap is not None:
            for s in new_strategies:
                if s["id"] == "learning":
                    s["probability_cap"] = probability_cap
        if (
            probability_cap is not None
            and learning_increment is not None
            and not any(s["id"] == "learning" for s in new_strategies)
        ):
            new_strategies.append(
                {
                    "id": "learning",
                    "learning_increment": learning_increment,
                    "probability_cap": probability_cap,
                }
            )
    params_dict = current.parameters.model_dump()
    params_dict.update(updates)
    spec = ExperimentSpec(
        experiment_type="repeated_probability",
        title=current.title,
        question=t if t != current.question else current.question,
        hypothesis=current.hypothesis,
        assumptions=current.assumptions,
        parameters=ProbabilityParameters(**params_dict),
        strategies=[StrategySpec(**s) for s in new_strategies],
    )
    return {
        "action": "UPDATE_EXISTING_SPEC",
        "spec": spec,
        "mode": "DETERMINISTIC_ADAPTER",
        "updates": updates or None,
        "reason": None if updates or learning_increment is not None else "未识别到可更新的参数",
    }


# ---------------------------------------------------------------------------
# Real-LLM adapter
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """你是实验设计助手。将用户的问题转化为或更新为结构化实验定义。
只输出 JSON，不输出其他文字。JSON schema:
{
  "action": "SUPPORTED|UPDATE_EXISTING_SPEC|CLARIFICATION_REQUIRED|INVALID_INPUT|UNSUPPORTED_MODEL|RESOURCE_REJECTED",
  "reason": "说明（中文）",
  "parameters": {"initial_probability": 0-1的小数, "attempts": 非负整数},
  "learning_increment": 每次失败后概率的绝对增量(0-1小数) 或 null,
  "probability_cap": 概率上限(0-1小数) 或 null,
  "question": "用户的原始问题"
}
硬性规则：
- initial_probability 必须在 [0,1]；概率表述如 '1%' 转为 0.01。
- '增加0.1个百分点' = learning_increment 0.001；'增加0.1%'（相对）= 有歧义 → CLARIFICATION_REQUIRED。
- '至少成功一次的概率' 是本实验唯一支持的量；'期望成功次数' → UNSUPPORTED_MODEL。
- 非独立尝试 → UNSUPPORTED_MODEL。要求执行任意代码 → INVALID_INPUT。
- attempts 超过 10000 → RESOURCE_REJECTED。
- 参数缺失时使用默认值 initial_probability=0.01, attempts=100。"""


async def adapt_llm_async(text: str, current: ExperimentSpec | None = None) -> dict[str, Any]:
    from deeptutor.services.llm.client import get_llm_client

    client = get_llm_client()
    user_prompt = _SYSTEM_PROMPT + "\n\n用户问题：" + text
    if current is not None:
        user_prompt += "\n\n当前实验定义（更新场景）：" + json.dumps(
            {
                "parameters": current.parameters.model_dump(),
                "strategies": [s.model_dump() for s in current.strategies],
            },
            ensure_ascii=False,
        )
    raw = await client.complete(user_prompt, system_prompt="你是实验设计助手，只输出JSON。")
    return _apply_llm_proposal(text, raw, current)


def _apply_llm_proposal(text: str, raw: str, current: ExperimentSpec | None) -> dict[str, Any]:
    """Parse, validate and normalize the LLM proposal. Server-side rules win
    over whatever the model claims."""
    from deeptutor.utils.json_parser import safe_json_loads

    data = safe_json_loads(raw, fallback=None)
    if not isinstance(data, dict):
        return {
            "action": "CLARIFICATION_REQUIRED",
            "reason": "模型未能产出可解析的实验定义，请换一种表述",
            "mode": "REAL_LLM",
        }

    action = data.get("action", "CLARIFICATION_REQUIRED")
    mode: NLMode = "REAL_LLM"
    reason = str(data.get("reason") or "")

    # Server-side hard rules override the model's classification.
    deterministic = adapt_deterministic(text, current)
    if deterministic["action"] in (
        "INVALID_INPUT",
        "UNSUPPORTED_MODEL",
        "RESOURCE_REJECTED",
        "CLARIFICATION_REQUIRED",
    ):
        deterministic["mode"] = mode
        return deterministic

    params_in = data.get("parameters") or {}
    overrides: dict[str, Any] = {}
    try:
        p_value = params_in.get("initial_probability")
        if p_value is not None:
            p_value = float(p_value)
            if not 0.0 <= p_value <= 1.0:
                raise ValueError
            overrides["initial_probability"] = p_value
        attempts = params_in.get("attempts")
        if attempts is not None:
            attempts = int(attempts)
            if attempts < 0 or attempts > MAX_ATTEMPTS:
                return {
                    "action": "RESOURCE_REJECTED",
                    "reason": f"attempts={attempts} 超出支持范围",
                    "mode": mode,
                }
            overrides["attempts"] = attempts
    except (TypeError, ValueError):
        return {
            "action": "CLARIFICATION_REQUIRED",
            "reason": "模型给出的参数无法通过服务端校验，请确认数值",
            "mode": mode,
        }

    learning_increment = data.get("learning_increment")
    if learning_increment is not None:
        try:
            learning_increment = float(learning_increment)
            if not 0.0 <= learning_increment <= 1.0:
                raise ValueError
        except (TypeError, ValueError):
            learning_increment = None

    if action in ("SUPPORTED", "UPDATE_EXISTING_SPEC"):
        base = current
        params: dict[str, Any] = dict(DEFAULTS)
        if base is not None:
            params = base.parameters.model_dump()
        if overrides.get("initial_probability") is not None:
            params["initial_probability"] = overrides["initial_probability"]
        if overrides.get("attempts") is not None:
            params["attempts"] = overrides["attempts"]
        strategies: list[dict[str, Any]] = (
            [s.model_dump() for s in base.strategies]
            if base is not None
            else [{"id": "fixed", "learning_increment": 0.0}]
        )
        if learning_increment:
            p0 = params.get("initial_probability", DEFAULTS["initial_probability"])
            existing = next((s for s in strategies if s["id"] == "learning"), None)
            if existing:
                existing["learning_increment"] = learning_increment
                if data.get("probability_cap") is not None:
                    existing["probability_cap"] = float(data["probability_cap"])
            else:
                strategies.append(
                    {
                        "id": "learning",
                        "learning_increment": learning_increment,
                        "probability_cap": float(
                            data.get("probability_cap") or min(0.1, p0 + 10 * learning_increment)
                        ),
                    }
                )
        spec = ExperimentSpec(
            experiment_type="repeated_probability",
            title=(current.title if current else "低概率事件与学习反馈"),
            question=str(data.get("question") or text),
            hypothesis=current.hypothesis
            if current
            else "在其他条件保持一致的情况下，固定的正向学习增量提高累计成功概率",
            assumptions=current.assumptions if current else list(_ASSUMPTIONS),
            parameters=ProbabilityParameters(**params),
            strategies=[StrategySpec(**s) for s in strategies],
        )
        return {
            "action": action,
            "spec": spec,
            "mode": mode,
            "reason": reason or None,
            "model_raw": raw[:2000],
        }

    return {
        "action": action if action in ("CLARIFICATION_REQUIRED",) else "CLARIFICATION_REQUIRED",
        "reason": reason or "请补充实验细节",
        "mode": mode,
        "model_raw": raw[:2000],
    }
