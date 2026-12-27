"""ExperimentCapability — minimal native runtime integration (S0.2B B01).

An explicit experiment mode (never auto-routed away from chat): the user's
message goes through the understanding pipeline, progress is streamed via
the standard per-turn StreamBus, and the structured draft/state is published
through ``emit_capability_result`` so the same envelope rules as every other
capability apply. No second agent loop: understanding is a single structured
LLM call plus deterministic post-processing (B02).
"""

from __future__ import annotations

from typing import Any

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.core.capability_protocol import TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.bootstrap.builtin_capabilities import (
    builtin_capability_manifest,
)
from deeptutor.runtime.stream_bus import StreamBus


class ExperimentCapability(TurnCapability):
    manifest = builtin_capability_manifest("experiment")

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        from deeptutor.runtime.agentic.usage import UsageTracker

        usage = UsageTracker()

        session_id = context.session_id or "default"
        user_message = context.user_message or ""

        async with stream.stage("understanding", source=self.name):
            await stream.progress("正在理解你的实验想法…", source=self.name, stage="understanding")
            from deeptutor.experiments.drafts import DraftManager
            from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
            from deeptutor.experiments.semantic_session import SemanticSession, enabled, key
            from deeptutor.experiments.store import get_experiment_store

            if enabled():
                if not context.session_id:
                    raise ValueError("missing session")
                manager = SemanticSession(get_experiment_store())
                revision = manager.read(session_id).get("revision", 0)
                try:
                    outcome = await manager.message(
                        session_id,
                        user_message,
                        getattr(context, "turn_id", None) or key(),
                        revision,
                        True,
                    )
                    outcome["agent_output"] = outcome.get("message") or "请检查草稿"
                except ValueError:
                    outcome = {"action": "REJECTED", "agent_output": "无法验证本轮建议，未执行。"}
                await emit_capability_result(stream, outcome, source=self.name, usage=usage)
                return
            drafts = DraftManager(get_experiment_store())
            pipeline = UnderstandingPipeline(drafts)
            outcome = await pipeline.handle_message(session_id, user_message)

        draft = outcome.get("draft")
        payload: dict[str, Any] = {
            "action": outcome["action"],
            "message": outcome.get("message"),
        }
        if draft is not None:
            payload["draft"] = {
                "draft_id": draft["draft_id"],
                "revision": draft["revision"],
                "status": draft["status"],
                "pending_questions": draft["pending_questions"],
                "provenance": draft["provenance"],
                "spec": draft["spec"].model_dump(mode="json"),
                "experiment_id": draft.get("experiment_id"),
            }
            if draft["pending_questions"]:
                async with stream.stage("clarification", source=self.name):
                    questions = "；".join(q.get("question", "") for q in draft["pending_questions"])
                    await stream.progress(
                        f"需要澄清：{questions}", source=self.name, stage="clarification"
                    )
        else:
            await stream.progress(payload.get("message") or "该消息未形成实验。", source=self.name)

        # 完整草稿以结构化负载发布；前端可直接渲染/继续确认
        await emit_capability_result(
            stream,
            {
                "agent_output": (
                    "已生成实验草稿（见实验面板）。"
                    if draft is not None
                    else (payload.get("message") or "已完成。")
                ),
                **payload,
                "metadata": {"capability": self.name},
            },
            source=self.name,
            usage=usage,
        )
