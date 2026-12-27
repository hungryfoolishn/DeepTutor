"""Frozen offline routing check. No live provider, no execution or auto-confirmation."""

import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from deeptutor.experiments.drafts import DraftManager
from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
from deeptutor.experiments.store import ExperimentStore


async def evaluate(db):
    dataset = Path("tests/experiments/evaluation/scenarios.json").read_bytes()
    store = ExperimentStore(db)
    pipeline = UnderstandingPipeline(DraftManager(store), use_llm=False)
    results = []
    for row in json.loads(dataset):
        for turn in row["turns"]:
            out = await pipeline.handle_message(str(row["id"]), turn)
        draft = out["draft"]
        state = (
            "refuse"
            if out["action"] in {"UNSUPPORTED", "NON_EXPERIMENT"} or not draft
            else ("ask" if draft["pending_questions"] else "ready")
        )
        results.append(
            dict(
                id=row["id"],
                actual=state,
                expected=row["expected"],
                matched=state == row["expected"],
            )
        )
    assert not store.list_experiments()
    store.close()
    print(
        json.dumps(
            dict(
                mode="DETERMINISTIC_ADAPTER",
                sha256=hashlib.sha256(dataset).hexdigest(),
                matched=sum(row["matched"] for row in results),
                results=results,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        asyncio.run(evaluate(Path(root) / "eval.db"))
