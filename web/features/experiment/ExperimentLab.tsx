"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FlaskConical, Loader2, RefreshCw, Download, GitCompare, Play, Save } from "lucide-react";
import { apiFetch, apiUrl } from "@/lib/api";

import {
  DEFAULT_SPEC,
  MODEL_DISCLAIMER,
  compareVersions,
  createExperiment,
  createVersion,
  executeRun,
  exportRun,
  listExperiments,
  listRuns,
  listVersions,
  parseExperimentText,
  predictionFeedback,
  submitPrediction,
  skipPrediction,
  listPredictions,
  getVersionSpec,
  type CurvePoint,
  type ExperimentResultEnvelope,
  type ExperimentSpec,
  type ExperimentSummary,
  type ExperimentVersion,
  type ParseOutcome,
  type PredictionFeedback as PredictionFeedbackData,
  type PredictionRow,
  type RunOutcome,
} from "@/lib/experiment-api";

// ── small chart helper (chart.js/auto, same pattern as VisualizationViewer) ──

function LineChart({
  datasets,
  xLabel,
  yLabel,
  yMax,
}: {
  datasets: { label: string; points: CurvePoint[]; color: string; borderDash?: number[] }[];
  xLabel: string;
  yLabel: string;
  yMax?: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let cancelled = false;
    let chart: { destroy: () => void } | null = null;
    (async () => {
      const mod = await import("chart.js/auto");
      if (cancelled || !canvasRef.current) return;
      const Chart = mod.default;
      chart = new Chart(canvasRef.current, {
        type: "line",
        data: {
          datasets: datasets.map((d) => ({
            label: d.label,
            data: d.points.map((p) => ({ x: p.x, y: p.y * 100 })),
            borderColor: d.color,
            backgroundColor: d.color + "22",
            borderDash: d.borderDash,
            borderWidth: 2,
            pointRadius: 0,
            pointHitRadius: 8,
            tension: 0.15,
          })),
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          parsing: false,
          scales: {
            x: { type: "linear", title: { display: true, text: xLabel } },
            y: {
              min: 0,
              max: yMax ?? 100,
              title: { display: true, text: yLabel },
              ticks: { callback: (v) => `${v}%` },
            },
          },
          plugins: {
            tooltip: {
              callbacks: {
                label: (item) =>
                  `${item.dataset.label}: ${(item.parsed.y as number).toFixed(4)}%（第 ${item.parsed.x} 次/次）`,
              },
            },
            legend: { position: "bottom" },
          },
        },
      });
    })();
    return () => {
      cancelled = true;
      chart?.destroy();
    };
  }, [datasets, xLabel, yLabel, yMax]);
  return (
    <div className="h-64 w-full">
      <canvas ref={canvasRef} />
    </div>
  );
}

function BarChart({
  rows,
}: {
  rows: { label: string; value: number; color: string }[];
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let cancelled = false;
    let chart: { destroy: () => void } | null = null;
    (async () => {
      const mod = await import("chart.js/auto");
      if (cancelled || !canvasRef.current) return;
      const Chart = mod.default;
      chart = new Chart(canvasRef.current, {
        type: "bar",
        data: {
          labels: rows.map((r) => r.label),
          datasets: [
            {
              data: rows.map((r) => r.value * 100),
              backgroundColor: rows.map((r) => r.color),
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: {
            y: { min: 0, max: 100, ticks: { callback: (v) => `${v}%` } },
          },
          plugins: {
            tooltip: {
              callbacks: { label: (item) => `${(item.parsed.y as number).toFixed(4)}%` },
            },
            legend: { display: false },
          },
        },
      });
    })();
    return () => {
      cancelled = true;
      chart?.destroy();
    };
  }, [rows]);
  return (
    <div className="h-56 w-full">
      <canvas ref={canvasRef} />
    </div>
  );
}

// ── formatting helpers ──

const pct = (v: number | null | undefined, digits = 4) =>
  v === null || v === undefined ? "—" : `${(v * 100).toFixed(digits)}%`;

const STRATEGY_COLORS: Record<string, string> = {
  fixed: "#3b82f6",
  learning: "#10b981",
};
const STRATEGY_LABELS: Record<string, string> = {
  fixed: "固定概率",
  learning: "学习反馈",
};

type Panel = "parameters" | "prediction" | "results";

// ── main component ──

export default function ExperimentLab() {
  const [experiments, setExperiments] = useState<ExperimentSummary[]>([]);
  const [experimentId, setExperimentId] = useState<string | null>(null);
  const [versions, setVersions] = useState<ExperimentVersion[]>([]);
  const [activeVersion, setActiveVersion] = useState<ExperimentVersion | null>(null);
  const [spec, setSpec] = useState<ExperimentSpec>(DEFAULT_SPEC);
  const [result, setResult] = useState<ExperimentResultEnvelope | null>(null);
  const [resultDigest, setResultDigest] = useState<string>("");
  const [resultStale, setResultStale] = useState<boolean>(false);
  const [predictions, setPredictions] = useState<PredictionRow[]>([]);
  const [feedback, setFeedback] = useState<Record<string, PredictionFeedbackData>>({});
  const [runs, setRuns] = useState<{ id: string; status: string; started_at: string | null }[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState<string>("");

  // NL input
  const [nlText, setNlText] = useState("");
  const [useLlm, setUseLlm] = useState(true);
  const [parseOutcome, setParseOutcome] = useState<ParseOutcome | null>(null);

  // prediction form
  const [predValue, setPredValue] = useState("90");
  const [predConfidence, setPredConfidence] = useState("80");
  const [predReason, setPredReason] = useState("我认为尝试100次应该已经接近必然成功");
  const [predStrategy, setPredStrategy] = useState("fixed");

  // compare
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareData, setCompareData] = useState<Record<string, unknown> | null>(null);

  const refreshLists = useCallback(async () => {
    const { experiments } = await listExperiments();
    setExperiments(experiments);
    return experiments;
  }, []);

  const loadExperiment = useCallback(async (expId: string) => {
    setLoading(true);
    try {
      const { versions } = await listVersions(expId);
      setVersions(versions);
      const latest = versions[versions.length - 1];
      if (latest) {
        await selectVersion(latest.id);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  const selectVersion = useCallback(async (versionId: string) => {
    setLoading(true);
    try {
      const loadedSpec = await getVersionSpec(versionId);
      setSpec(loadedSpec);
      setActiveVersion({ id: versionId } as ExperimentVersion);
      setResult(null);
      setResultDigest("");
      setResultStale(false);
      setFeedback({});
      const [{ predictions }, { runs }] = await Promise.all([
        listPredictions(versionId),
        listRuns(versionId),
      ]);
      setPredictions(predictions);
      setRuns(runs.map((r) => ({ id: r.id, status: r.status, started_at: r.started_at })));
      const succeeded = runs.filter((r) => r.status === "SUCCEEDED")[0];
      if (succeeded) {
        const outcome = await runResult(succeeded.id);
        if (outcome) {
          setResult(outcome);
          // if the frozen spec digest differs from the loaded one, mark stale
        }
      }
      if (loadedSpec.strategies.length && !loadedSpec.strategies.some((s) => s.id === predStrategy)) {
        setPredStrategy(loadedSpec.strategies[0].id);
      }
    } finally {
      setLoading(false);
    }
  }, [predStrategy]);

  const runResult = async (runId: string): Promise<ExperimentResultEnvelope | null> => {
    try {
      const response = await apiFetch(apiUrl(`/api/experiment-runs/${runId}/result`));
      if (!response.ok) return null;
      const body = await response.json();
      setResultDigest(body.result_digest ?? "");
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      delete (body as any).result_digest;
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      delete (body as any).created_at;
      return body as ExperimentResultEnvelope;
    } catch {
      return null;
    }
  };

  useEffect(() => {
    (async () => {
      const experiments = await refreshLists();
      // deep-link restore (?exp= / ?ver=) else latest experiment
      const params = new URLSearchParams(window.location.search);
      const verId = params.get("ver");
      const expId = params.get("exp") ?? experiments[0]?.id;
      if (expId) {
        setExperimentId(expId);
        const { versions } = await listVersions(expId);
        setVersions(versions);
        const target = verId && versions.find((v) => v.id === verId)
          ? verId
          : versions[versions.length - 1]?.id;
        if (target) await selectVersion(target);
      }
    })().catch((e) => setMessage(`加载失败：${e}`));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // mark stale results when draft params drift from the frozen version
  useEffect(() => {
    setResultStale(
      !!result &&
      !!activeVersion &&
      JSON.stringify({
        p: spec.parameters.initial_probability,
        n: spec.parameters.attempts,
        seed: spec.parameters.seed,
      }) !==
        JSON.stringify({
          p: result.parameters.initial_probability,
          n: result.parameters.attempts,
          seed: result.parameters.seed,
        }),
    );
  }, [spec, result, activeVersion]);

  // ── actions ──

  const handleParse = async () => {
    if (!nlText.trim()) return;
    setLoading(true);
    setMessage("");
    try {
      const outcome = await parseExperimentText(nlText, useLlm, result ? null : spec);
      setParseOutcome(outcome);
      if (outcome.spec) setSpec(outcome.spec);
      if (outcome.action === "SUPPORTED" || outcome.action === "UPDATE_EXISTING_SPEC") {
        setMessage(
          outcome.mode === "REAL_LLM"
            ? "已由真实模型生成实验草稿（未经后端校验前不会执行）"
            : "已生成实验草稿（确定性适配器）",
        );
      }
    } catch (e) {
      setMessage(`解析失败：${e}`);
    } finally {
      setLoading(false);
    }
  };

  const confirmDraft = async () => {
    setLoading(true);
    setMessage("");
    try {
      if (!experimentId) {
        const created = await createExperiment(spec);
        setExperimentId(created.experiment.id);
        await refreshLists();
        await loadExperiment(created.experiment.id);
        setMessage(`实验已创建：${created.experiment.id}（版本 V${created.version.version_number}）`);
      } else {
        const version = await createVersion(experimentId, spec);
        await refreshLists();
        await loadExperiment(experimentId);
        if (version.reused) {
          setMessage("参数与当前版本一致，未创建重复版本");
        } else {
          setMessage(`已保存新版本 V${version.version_number}`);
        }
      }
      setParseOutcome(null);
    } catch (e) {
      setMessage(`保存失败：${e}`);
    } finally {
      setLoading(false);
    }
  };

  const ensurePredictionGate = async (strategyIds: string[]): Promise<boolean> => {
    // Prediction First (R2): the first run of a version requires an explicit
    // prediction or skip per strategy before any result can be revealed.
    const existing = new Set(predictions.map((p) => p.strategy_id));
    const missing = strategyIds.filter((s) => !existing.has(s));
    if (missing.length === 0) return true;
    const ok = window.confirm(
      "Prediction First：正式运行前需要先提交实验前预测（或明确跳过）。\n" +
        `待处理策略：${missing.join("、")}\n` +
        "点击确定将按当前预测表单为每个策略记录预测；点击取消放弃运行。",
    );
    if (!ok) return false;
    for (const sid of missing) {
      const value = Number(predValue) / 100;
      if (Number.isNaN(value) || value < 0 || value > 1) {
        setMessage("预测概率必须在 0–100% 之间");
        return false;
      }
      const row = await submitPrediction(
        activeVersion!.id,
        sid,
        value,
        Number(predConfidence) / 100,
        predReason,
      );
      setPredictions((prev) => [...prev, row]);
    }
    return true;
  };

  const handleRun = async (idempotencyKey?: string) => {
    if (!activeVersion) {
      setMessage("请先保存实验（创建版本）");
      return;
    }
    setLoading(true);
    setMessage("");
    try {
      const ok = await ensurePredictionGate(spec.strategies.map((s) => s.id));
      if (!ok) return;
      const outcome: RunOutcome = await executeRun(activeVersion.id, idempotencyKey);
      if (outcome.result) {
        setResult(outcome.result);
        setResultDigest(outcome.result_digest);
        setResultStale(false);
        const fb: Record<string, PredictionFeedbackData> = {};
        for (const s of outcome.result.strategies) {
          try {
            fb[s.strategy_id] = await predictionFeedback(activeVersion.id, s.strategy_id);
          } catch {
            /* no prediction for this strategy */
          }
        }
        setFeedback(fb);
        const { runs } = await listRuns(activeVersion.id);
        setRuns(runs.map((r) => ({ id: r.id, status: r.status, started_at: r.started_at })));
        setMessage(
          `运行完成 run_id=${outcome.run_id}` +
            (idempotencyKey ? `（幂等键 ${idempotencyKey}${outcome.reused ? "，复用已有运行" : ""}）` : ""),
        );
      } else {
        setMessage(`运行状态：${outcome.status}`);
      }
    } catch (e) {
      setMessage(`运行失败：${e}`);
    } finally {
      setLoading(false);
    }
  };

  const handleSkipPrediction = async () => {
    if (!activeVersion) return;
    const row = await skipPrediction(activeVersion.id, predStrategy);
    setPredictions((prev) => [...prev, row]);
    setMessage(`已跳过 ${STRATEGY_LABELS[predStrategy] ?? predStrategy} 的预测（记录为 SKIPPED）`);
  };

  const handleCompare = async () => {
    if (!experimentId || versions.length < 2) {
      setMessage("至少需要两个版本才能对比");
      return;
    }
    setLoading(true);
    try {
      const data = await compareVersions(versions.map((v) => v.id));
      setCompareData(data);
      setCompareOpen(true);
    } catch (e) {
      setMessage(`对比失败：${e}`);
    } finally {
      setLoading(false);
    }
  };

  const handleExport = async (fmt: "json" | "md") => {
    if (!result || !activeVersion) return;
    const { runs } = await listRuns(activeVersion.id);
    const latestSucceeded = runs.find((r) => r.status === "SUCCEEDED");
    if (!latestSucceeded) {
      setMessage("没有可导出的成功运行");
      return;
    }
    const exported = await exportRun(latestSucceeded.id);
    let content: string;
    let mime: string;
    if (fmt === "json") {
      content = JSON.stringify(exported, null, 2);
      mime = "application/json";
    } else {
      const f = exported.finding as Record<string, unknown>;
      const lines: string[] = [
        `# 实验发现：${(f.question as string) ?? ""}`,
        "",
        `## 假设`,
        `${(f.hypothesis as string) ?? ""}`,
        "",
        `## 模型假设与限制`,
        ...(((f.model as Record<string, string[]>).assumptions ?? []).map((a) => `- ${a}`)),
        ...(((f.model as Record<string, string[]>).limitations ?? []).map((a) => `- ${a}`)),
        "",
        `## 参数`,
        `\`${JSON.stringify(f.parameters)}\``,
        "",
        `## 结果与预测对比`,
        "",
        "| 策略 | 理论 | 模拟 | 个人预测 | 偏差（百分点） |",
        "|---|---:|---:|---:|---:|",
      ];
      for (const row of f.results as Record<string, unknown>[]) {
        const pred = row.prediction as Record<string, unknown>;
        lines.push(
          `| ${STRATEGY_LABELS[row.strategy_id as string] ?? row.strategy_id} | ${pct(row.analytical as number)} | ${pct(row.simulated as number)} | ${pred.predicted_probability !== null ? pct(pred.predicted_probability as number) : "—"} | ${pred.forecast_error_pp !== null && pred.forecast_error_pp !== undefined ? (pred.forecast_error_pp as number).toFixed(4) : "—"} |`,
        );
      }
      lines.push(
        "",
        `## 认知修正建议（候选，未确认）`,
        JSON.stringify(f.cognitive_revision_proposal, null, 2),
        "",
        `## 证据`,
        `\`spec_digest=${(f.evidence as Record<string, string>).spec_digest}\``,
        `\`result_digest=${(f.evidence as Record<string, string>).result_digest}\``,
      );
      content = lines.join("\n");
      mime = "text/markdown";
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `experiment-finding-${latestSucceeded.id}.${fmt === "json" ? "json" : "md"}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const hasPredictionFor = (sid: string) =>
    predictions.some((p) => p.strategy_id === sid && p.prediction_timing === "PRE_RESULT");

  // ── render ──

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <FlaskConical className="h-5 w-5 text-[var(--primary)]" />
        <h1 className="text-lg font-semibold">实验场 Experiment Lab</h1>
        <span className="text-xs text-[var(--muted-foreground)]">
          S0.1 · repeated_probability · 确定性计算引擎
        </span>
        <div className="ml-auto flex items-center gap-2">
          {loading && <Loader2 className="h-4 w-4 animate-spin" />}
        </div>
      </div>

      {message && (
        <div className="mx-4 mt-2 rounded-md border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-xs">
          {message}
        </div>
      )}

      <div className="flex min-h-0 flex-1 gap-3 overflow-hidden p-4">
        {/* 左栏：实验列表与版本 */}
        <aside className="hidden w-52 shrink-0 flex-col gap-3 overflow-y-auto lg:flex">
          <div className="rounded-lg border p-3">
            <div className="mb-2 text-sm font-medium">我的实验</div>
            {experiments.length === 0 && (
              <div className="text-xs text-[var(--muted-foreground)]">暂无实验，先在下方输入想法</div>
            )}
            {experiments.map((exp) => (
              <button
                key={exp.id}
                className={`mb-1 block w-full truncate rounded px-2 py-1.5 text-left text-xs hover:bg-[var(--muted)] ${
                  exp.id === experimentId ? "bg-[var(--muted)] font-medium" : ""
                }`}
                onClick={async () => {
                  setExperimentId(exp.id);
                  await loadExperiment(exp.id);
                }}
                title={`${exp.title} (${exp.id})`}
              >
                {exp.title}
              </button>
            ))}
          </div>
          {experimentId && (
            <div className="rounded-lg border p-3">
              <div className="mb-2 text-sm font-medium">历史版本</div>
              {versions.map((v) => (
                <button
                  key={v.id}
                  className={`mb-1 block w-full rounded px-2 py-1.5 text-left text-xs hover:bg-[var(--muted)] ${
                    v.id === activeVersion?.id ? "bg-[var(--muted)] font-medium" : ""
                  }`}
                  onClick={() => selectVersion(v.id)}
                >
                  V{v.version_number} · {v.spec_digest.slice(0, 8)}
                </button>
              ))}
              <button
                className="mt-2 flex w-full items-center justify-center gap-1 rounded border px-2 py-1 text-xs hover:bg-[var(--muted)]"
                onClick={handleCompare}
              >
                <GitCompare className="h-3 w-3" /> 对比版本
              </button>
            </div>
          )}
        </aside>

        {/* 中栏：问题 / 预测 / 图表 / 认知反馈 */}
        <main className="flex min-w-0 flex-1 flex-col gap-4 overflow-y-auto pr-1">
          {/* 原始问题与假设 */}
          <section className="rounded-lg border p-4">
            <div className="mb-1 text-sm font-medium">原始问题</div>
            <p className="text-sm text-[var(--muted-foreground)]">{spec.question}</p>
            <div className="mt-2 text-xs text-[var(--muted-foreground)]">
              假设：{spec.hypothesis}
            </div>
            <ul className="mt-1 list-disc pl-5 text-xs text-[var(--muted-foreground)]">
              {spec.assumptions.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
          </section>

          {/* 实验前预测 */}
          <section className="rounded-lg border p-4">
            <div className="mb-2 flex items-center justify-between">
              <div className="text-sm font-medium">实验前预测（Prediction First）</div>
              <span className="text-xs text-[var(--muted-foreground)]">
                {spec.strategies.map((s) => hasPredictionFor(s.id) ? "✓" : "○").join(" ")}
              </span>
            </div>
            <div className="flex flex-wrap items-end gap-3 text-xs">
              <label className="flex flex-col gap-1">
                策略
                <select
                  className="rounded border bg-transparent px-2 py-1"
                  value={predStrategy}
                  onChange={(e) => setPredStrategy(e.target.value)}
                >
                  {spec.strategies.map((s) => (
                    <option key={s.id} value={s.id}>
                      {STRATEGY_LABELS[s.id] ?? s.id}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1">
                预测至少成功一次的概率（%）
                <input
                  type="number" min={0} max={100} step={0.1}
                  className="w-32 rounded border bg-transparent px-2 py-1"
                  value={predValue}
                  onChange={(e) => setPredValue(e.target.value)}
                />
              </label>
              <label className="flex flex-col gap-1">
                置信度（%）
                <input
                  type="number" min={0} max={100} step={1}
                  className="w-24 rounded border bg-transparent px-2 py-1"
                  value={predConfidence}
                  onChange={(e) => setPredConfidence(e.target.value)}
                />
              </label>
              <label className="flex min-w-48 flex-1 flex-col gap-1">
                理由
                <input
                  className="rounded border bg-transparent px-2 py-1"
                  value={predReason}
                  onChange={(e) => setPredReason(e.target.value)}
                />
              </label>
              <button
                className="rounded border px-3 py-1.5 hover:bg-[var(--muted)]"
                onClick={async () => {
                  if (!activeVersion) { setMessage("请先保存实验"); return; }
                  try {
                    const value = Number(predValue) / 100;
                    const row = await submitPrediction(
                      activeVersion.id, predStrategy, value,
                      Number(predConfidence) / 100, predReason);
                    setPredictions((prev) => [...prev.filter((p) => p.prediction_id !== row.prediction_id), row]);
                    setMessage("预测已提交（PRE_RESULT，提交后不可覆盖）");
                  } catch (e) { setMessage(`预测提交失败：${e}`); }
                }}
              >
                提交预测
              </button>
              <button
                className="rounded border px-3 py-1.5 hover:bg-[var(--muted)]"
                onClick={handleSkipPrediction}
              >
                跳过预测
              </button>
            </div>
            {predictions.length > 0 && (
              <div className="mt-2 text-xs text-[var(--muted-foreground)]">
                已记录：
                {predictions.map((p) => (
                  <span key={p.prediction_id} className="mr-3">
                    {STRATEGY_LABELS[p.strategy_id] ?? p.strategy_id}：{p.predicted_probability !== null ? pct(p.predicted_probability, 1) : "—"}（{p.prediction_timing}）
                  </span>
                ))}
              </div>
            )}
          </section>

          {/* 结果区 */}
          {result && (
            <>
              {resultStale && (
                <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs">
                  参数已修改，下方结果为历史版本数据。点击「运行实验」重新计算。
                </div>
              )}
              {/* 理论值 / 模拟值 */}
              <section className="grid grid-cols-2 gap-3 md:grid-cols-4">
                {result.strategies.map((s) => (
                  <div key={s.strategy_id} className="rounded-lg border p-3">
                    <div className="text-xs text-[var(--muted-foreground)]">
                      {STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id}
                    </div>
                    <div className="mt-1 text-2xl font-semibold">{pct(s.analytical_probability)}</div>
                    <div className="text-xs text-[var(--muted-foreground)]">
                      模拟 {pct(s.simulated_probability)} · CI [{pct(s.ci95_low, 2)}, {pct(s.ci95_high, 2)}]
                    </div>
                    <div className={`mt-1 text-xs ${s.check_passed ? "text-emerald-600" : "text-red-600"}`}>
                      统计校验 {s.check_passed ? "PASS" : "FAIL"}
                    </div>
                  </div>
                ))}
              </section>

              {/* 图表 A：累计成功概率曲线 */}
              <section className="rounded-lg border p-4">
                <div className="mb-2 text-sm font-medium">
                  图表 A · 累计成功概率曲线（至少成功一次）
                </div>
                <LineChart
                  datasets={result.strategies.map((s) => ({
                    label: STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id,
                    points: s.probability_curve,
                    color: STRATEGY_COLORS[s.strategy_id] ?? "#888",
                  }))}
                  xLabel="尝试次数"
                  yLabel="累计概率"
                />
              </section>

              {/* 图表 B：Monte Carlo 收敛曲线 */}
              <section className="rounded-lg border p-4">
                <div className="mb-2 text-sm font-medium">
                  图表 B · Monte Carlo 收敛曲线（真实累计模拟）
                </div>
                <LineChart
                  datasets={result.strategies.map((s) => ({
                    label: `${STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id} 模拟估计`,
                    points: s.convergence_curve,
                    color: STRATEGY_COLORS[s.strategy_id] ?? "#888",
                  }))}
                  xLabel="模拟次数"
                  yLabel="估计概率"
                />
              </section>

              {/* 图表 D：条件成功率 */}
              <section className="rounded-lg border p-4">
                <div className="mb-2 text-sm font-medium">
                  图表 D · 单次条件成功概率变化（学习反馈模型）
                </div>
                <LineChart
                  datasets={result.strategies.map((s) => ({
                    label: STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id,
                    points: s.condition_success_curve,
                    color: STRATEGY_COLORS[s.strategy_id] ?? "#888",
                  }))}
                  xLabel="尝试序号"
                  yLabel="该次条件成功率"
                  yMax={20}
                />
              </section>

              {/* 图表 C：策略与预测对比 */}
              <section className="rounded-lg border p-4">
                <div className="mb-2 text-sm font-medium">图表 C · 策略与预测对比</div>
                <BarChart
                  rows={[
                    ...result.strategies.map((s) => ({
                      label: `${STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id}·理论`,
                      value: s.analytical_probability,
                      color: STRATEGY_COLORS[s.strategy_id] ?? "#888",
                    })),
                    ...result.strategies.map((s) => ({
                      label: `${STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id}·模拟`,
                      value: s.simulated_probability,
                      color: (STRATEGY_COLORS[s.strategy_id] ?? "#888") + "99",
                    })),
                    ...Object.entries(feedback)
                      .filter(([, fb]) => fb.prediction.predicted_probability !== null)
                      .map(([sid, fb]) => ({
                        label: `${STRATEGY_LABELS[sid] ?? sid}·个人预测`,
                        value: fb.prediction.predicted_probability as number,
                        color: "#f59e0b",
                      })),
                  ]}
                />
                {Object.entries(feedback).map(([sid, fb]) => (
                  <div key={sid} className="mt-2 rounded bg-[var(--muted)] px-3 py-2 text-xs">
                    <b>{STRATEGY_LABELS[sid] ?? sid}</b>：
                    个人预测 {pct(fb.prediction.predicted_probability, 2)} ·
                    理论 {pct(fb.analytical_probability, 2)} ·
                    {fb.error_in_percentage_points >= 0 ? "高估" : "低估"}{" "}
                    {Math.abs(fb.error_in_percentage_points).toFixed(4)} 个百分点
                    （forecast_error = 预测 − 理论）
                  </div>
                ))}
              </section>

              {/* 假设边界与认知反馈 */}
              <section className="rounded-lg border p-4">
                <div className="mb-2 text-sm font-medium">假设边界与认知反馈</div>
                <p className="text-xs text-amber-700 dark:text-amber-400">{MODEL_DISCLAIMER}</p>
                <div className="mt-2 rounded bg-[var(--muted)] px-3 py-2 text-xs">
                  <div className="font-medium">可能的认知偏差（候选建议，需自行确认）：</div>
                  <div>原始直觉「尝试100次应该接近必然成功」在独立固定概率假设下并不成立：
                  63.4% 意味着约每三次这样的尝试就有一次全军覆没。
                  混淆「期望成功次数（=1）」与「至少成功一次的概率」是常见来源。</div>
                </div>
              </section>
            </>
          )}

          {/* 继续提出实验想法 */}
          <section className="rounded-lg border p-4">
            <div className="mb-2 text-sm font-medium">继续提出实验想法</div>
            <textarea
              className="min-h-16 w-full rounded border bg-transparent px-2 py-1 text-sm"
              placeholder="例如：如果每次失败之后成功率增加0.1个百分点呢？/ 把尝试次数调整成500次"
              value={nlText}
              onChange={(e) => setNlText(e.target.value)}
            />
            <div className="mt-2 flex items-center gap-3">
              <label className="flex items-center gap-1 text-xs">
                <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
                使用真实 LLM 解析
              </label>
              <button
                className="rounded border px-3 py-1.5 text-xs hover:bg-[var(--muted)]"
                onClick={handleParse}
                disabled={loading || !nlText.trim()}
              >
                解析为实验草稿
              </button>
              {parseOutcome && (
                <span
                  className={`text-xs ${
                    parseOutcome.action === "SUPPORTED" ||
                    parseOutcome.action === "UPDATE_EXISTING_SPEC"
                      ? "text-emerald-600"
                      : "text-amber-600"
                  }`}
                >
                  {parseOutcome.action}（{parseOutcome.mode}）
                  {parseOutcome.reason ? ` · ${parseOutcome.reason}` : ""}
                </span>
              )}
              {parseOutcome?.spec && (
                <button
                  className="rounded border px-3 py-1.5 text-xs hover:bg-[var(--muted)]"
                  onClick={confirmDraft}
                >
                  {experimentId ? "保存为新版本" : "确认创建实验"}
                </button>
              )}
            </div>
          </section>
        </main>

        {/* 右栏：参数与执行 */}
        <aside className="hidden w-72 shrink-0 flex-col gap-3 overflow-y-auto xl:flex">
          <div className="rounded-lg border p-3">
            <div className="mb-2 text-sm font-medium">实验参数</div>
            <div className="flex flex-col gap-3 text-xs">
              <label className="flex flex-col gap-1">
                初始成功概率：{pct(spec.parameters.initial_probability, 1)}
                <input
                  type="range" min={0} max={100} step={0.1}
                  value={spec.parameters.initial_probability * 100}
                  onChange={(e) =>
                    setSpec({ ...spec, parameters: { ...spec.parameters, initial_probability: Number(e.target.value) / 100 } })}
                />
              </label>
              <label className="flex flex-col gap-1">
                尝试次数：{spec.parameters.attempts}
                <input
                  type="range" min={0} max={1000} step={1}
                  value={Math.min(spec.parameters.attempts, 1000)}
                  onChange={(e) =>
                    setSpec({ ...spec, parameters: { ...spec.parameters, attempts: Number(e.target.value) } })}
                />
              </label>
              {spec.strategies.map((s, i) => (
                <div key={s.id} className="rounded border p-2">
                  <div className="mb-1 font-medium">{STRATEGY_LABELS[s.id] ?? s.id}</div>
                  <label className="flex flex-col gap-1">
                    失败后概率增量（个百分点）
                    <input
                      type="number" min={0} max={100} step={0.01}
                      className="rounded border bg-transparent px-2 py-1"
                      value={s.learning_increment * 100}
                      onChange={(e) => {
                        const strategies = [...spec.strategies];
                        strategies[i] = { ...s, learning_increment: Number(e.target.value) / 100 };
                        setSpec({ ...spec, strategies });
                      }}
                    />
                  </label>
                  {s.learning_increment > 0 && (
                    <label className="mt-1 flex flex-col gap-1">
                      成功率上限（%）
                      <input
                        type="number" min={0} max={100} step={0.5}
                        className="rounded border bg-transparent px-2 py-1"
                        value={(s.probability_cap ?? 0) * 100}
                        onChange={(e) => {
                          const strategies = [...spec.strategies];
                          strategies[i] = { ...s, probability_cap: Number(e.target.value) / 100 };
                          setSpec({ ...spec, strategies });
                        }}
                      />
                    </label>
                  )}
                </div>
              ))}
              <label className="flex flex-col gap-1">
                模拟次数
                <input
                  type="number" min={1} max={1000000} step={1000}
                  className="rounded border bg-transparent px-2 py-1"
                  value={spec.parameters.simulations}
                  onChange={(e) =>
                    setSpec({ ...spec, parameters: { ...spec.parameters, simulations: Number(e.target.value) } })}
                />
              </label>
              <label className="flex flex-col gap-1">
                随机种子
                <input
                  type="number" min={0} step={1}
                  className="rounded border bg-transparent px-2 py-1"
                  value={spec.parameters.seed}
                  onChange={(e) =>
                    setSpec({ ...spec, parameters: { ...spec.parameters, seed: Number(e.target.value) } })}
                />
              </label>
            </div>
            <div className="mt-3 flex flex-col gap-2">
              {activeVersion ? (
                <button
                  className="flex items-center justify-center gap-1 rounded bg-[var(--primary)] px-3 py-1.5 text-xs text-white hover:opacity-90"
                  onClick={() => handleRun()}
                  disabled={loading}
                >
                  <Play className="h-3 w-3" /> 运行实验
                </button>
              ) : (
                <button
                  className="flex items-center justify-center gap-1 rounded bg-[var(--primary)] px-3 py-1.5 text-xs text-white hover:opacity-90"
                  onClick={confirmDraft}
                  disabled={loading}
                >
                  <Save className="h-3 w-3" /> 创建实验并冻结 V1
                </button>
              )}
              <button
                className="flex items-center justify-center gap-1 rounded border px-3 py-1.5 text-xs hover:bg-[var(--muted)]"
                onClick={confirmDraft}
                disabled={loading}
              >
                <Save className="h-3 w-3" /> 保存为新版本
              </button>
              <button
                className="flex items-center justify-center gap-1 rounded border px-3 py-1.5 text-xs hover:bg-[var(--muted)]"
                onClick={() => handleRun(`rerun-${Date.now()}`)}
                disabled={loading || !activeVersion}
              >
                <RefreshCw className="h-3 w-3" /> 相同参数重新运行
              </button>
              <div className="flex gap-2">
                <button
                  className="flex flex-1 items-center justify-center gap-1 rounded border px-2 py-1.5 text-xs hover:bg-[var(--muted)]"
                  onClick={() => handleExport("json")}
                  disabled={!result}
                >
                  <Download className="h-3 w-3" /> JSON
                </button>
                <button
                  className="flex flex-1 items-center justify-center gap-1 rounded border px-2 py-1.5 text-xs hover:bg-[var(--muted)]"
                  onClick={() => handleExport("md")}
                  disabled={!result}
                >
                  <Download className="h-3 w-3" /> Markdown
                </button>
              </div>
            </div>
          </div>

          {/* 执行信息（默认折叠） */}
          {result && (
            <details className="rounded-lg border p-3 text-xs">
              <summary className="cursor-pointer text-sm font-medium">执行信息</summary>
              <div className="mt-2 flex flex-col gap-1 text-[var(--muted-foreground)]">
                <div>引擎：{result.engine_name} v{result.engine_version}</div>
                <div>执行方式：受信确定性引擎（进程内，无任意代码执行）</div>
                <div>Python：{result.python_version} · NumPy：{result.numpy_version}</div>
                <div>随机：seed={result.parameters.seed} · {result.strategies[0]?.rng_algorithm}</div>
                <div className="break-all">spec digest：{activeVersion ? versions.find((v) => v.id === activeVersion.id)?.spec_digest.slice(0, 16) : ""}…</div>
                <div className="break-all">result digest：{resultDigest.slice(0, 16)}…</div>
                <div>统计规则：{result.strategies[0]?.check_rule}</div>
              </div>
            </details>
          )}
        </aside>
      </div>

      {/* 版本对比弹层 */}
      {compareOpen && compareData && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-8"
          onClick={() => setCompareOpen(false)}
        >
          <div
            className="max-h-[80vh] w-full max-w-3xl overflow-y-auto rounded-xl bg-[var(--background)] p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 text-lg font-semibold">版本对比</div>
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b text-left text-[var(--muted-foreground)]">
                  <th className="py-1 pr-2">版本</th>
                  <th className="py-1 pr-2">初始概率</th>
                  <th className="py-1 pr-2">尝试次数</th>
                  <th className="py-1 pr-2">策略</th>
                  <th className="py-1 pr-2">理论结果</th>
                  <th className="py-1 pr-2">result digest</th>
                </tr>
              </thead>
              <tbody>
                {((compareData.versions ?? []) as Record<string, unknown>[]).map((v) => (
                  <tr key={v.version_id as string} className="border-b">
                    <td className="py-1.5 pr-2">V{v.version_number as number}</td>
                    <td className="py-1.5 pr-2">{pct((v.parameters as ExperimentSpec["parameters"]).initial_probability, 1)}</td>
                    <td className="py-1.5 pr-2">{(v.parameters as ExperimentSpec["parameters"]).attempts}</td>
                    <td className="py-1.5 pr-2">{(v.strategies as string[]).join("、")}</td>
                    <td className="py-1.5 pr-2">
                      {(v.result_summary as { analytical: number; strategy_id: string }[] | null)
                        ?.map((s) => `${STRATEGY_LABELS[s.strategy_id] ?? s.strategy_id}: ${pct(s.analytical, 2)}`)
                        .join(" · ") ?? "—"}
                    </td>
                    <td className="py-1.5 pr-2">{(v.result_digest as string | null)?.slice(0, 10) ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-4 text-right">
              <button
                className="rounded border px-3 py-1.5 text-sm hover:bg-[var(--muted)]"
                onClick={() => setCompareOpen(false)}
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
