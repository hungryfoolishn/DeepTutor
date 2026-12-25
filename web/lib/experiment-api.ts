import { apiFetch, apiUrl } from "@/lib/api";

// ── Cognitive Experiment Lab (S0.1) ──
// Thin typed client over /api/experiments*. The backend owns all authority:
// validation, versions, predictions, runs and results (R9) — this client only
// sends parameters and renders what the server returns.

export interface ExperimentParameters {
  initial_probability: number;
  attempts: number;
  simulations: number;
  seed: number;
}

export interface StrategySpec {
  id: string;
  learning_increment: number;
  probability_cap: number | null;
}

export interface ExperimentSpec {
  schema_version: string;
  experiment_type: string;
  title: string;
  question: string;
  hypothesis: string;
  assumptions: string[];
  parameters: ExperimentParameters;
  strategies: StrategySpec[];
}

export interface CurvePoint {
  x: number;
  y: number;
}

export interface StrategyResult {
  strategy_id: string;
  strategy: StrategySpec;
  analytical_probability: number;
  simulated_probability: number;
  simulations: number;
  success_count: number;
  failure_count: number;
  standard_error: number;
  ci95_low: number;
  ci95_high: number;
  seed: number;
  rng_algorithm: string;
  probability_curve: CurvePoint[];
  convergence_curve: CurvePoint[];
  condition_success_curve: CurvePoint[];
  check_passed: boolean;
  check_rule: string;
  result_digest: string;
}

export interface ExperimentResultEnvelope {
  parameters: ExperimentParameters;
  strategies: StrategyResult[];
  engine_name: string;
  engine_version: string;
  numpy_version: string;
  python_version: string;
}

export interface ExperimentSummary {
  id: string;
  owner_id: string;
  title: string;
  experiment_type: string;
  created_at: string;
}

export interface ExperimentVersion {
  id: string;
  experiment_id: string;
  version_number: number;
  parent_version_id: string | null;
  spec_digest: string;
  created_at: string;
  reused?: boolean;
}

export interface PredictionRow {
  prediction_id: string;
  experiment_id: string;
  version_id: string;
  strategy_id: string;
  predicted_probability: number | null;
  confidence: number | null;
  reasoning: string;
  created_at: string;
  prediction_timing: "PRE_RESULT" | "POST_RESULT" | "SKIPPED";
}

export interface PredictionFeedback {
  prediction: PredictionRow;
  analytical_probability: number;
  simulated_probability: number;
  forecast_error: number;
  absolute_error: number;
  error_in_percentage_points: number;
  result_digest: string;
}

export interface ExperimentRun {
  id: string;
  experiment_version_id: string;
  status: string;
  seed: number;
  engine_name: string;
  engine_version: string;
  execution_backend: string;
  error: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface RunOutcome {
  run_id: string;
  status: string;
  result: ExperimentResultEnvelope | null;
  result_digest: string;
  reused: boolean;
}

export interface ParseOutcome {
  action:
    | "SUPPORTED"
    | "UPDATE_EXISTING_SPEC"
    | "CLARIFICATION_REQUIRED"
    | "INVALID_INPUT"
    | "UNSUPPORTED_MODEL"
    | "RESOURCE_REJECTED";
  reason?: string;
  spec?: ExperimentSpec;
  mode?: string;
  clarifications?: string[];
}

export interface FindingExport {
  finding: Record<string, unknown>;
  raw: ExperimentResultEnvelope;
}

// ── API calls ──

export async function parseExperimentText(
  text: string,
  useLlm: boolean,
  currentSpec: ExperimentSpec | null,
): Promise<ParseOutcome> {
  return jsonFrom(
    await apiFetch(apiUrl("/api/experiments/parse"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        use_llm: useLlm,
        current_spec: currentSpec,
      }),
    }),
  );
}

export async function createExperiment(
  spec: ExperimentSpec,
): Promise<{ experiment: ExperimentSummary; version: ExperimentVersion }> {
  return jsonFrom(
    await apiFetch(apiUrl("/api/experiments"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ spec }),
    }),
  );
}

export async function listExperiments(): Promise<{ experiments: ExperimentSummary[] }> {
  return jsonFrom(
    await apiFetch(apiUrl("/api/experiments")));
}

export async function listVersions(
  experimentId: string,
): Promise<{ versions: ExperimentVersion[] }> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiments/${experimentId}/versions`)),
  );
}

export async function getVersion(versionId: string): Promise<ExperimentVersion> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}`)),
  );
}

export async function getVersionSpec(versionId: string): Promise<ExperimentSpec> {
  const row = (await jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}`)),
  )) as { spec_json: string };
  return JSON.parse(row.spec_json);
}

export async function createVersion(
  experimentId: string,
  spec: ExperimentSpec,
): Promise<ExperimentVersion> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiments/${experimentId}/versions`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ spec }),
    }),
  );
}

export async function submitPrediction(
  versionId: string,
  strategyId: string,
  predictedProbability: number,
  confidence: number,
  reasoning: string,
): Promise<PredictionRow> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}/predictions`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        strategy_id: strategyId,
        predicted_probability: predictedProbability,
        confidence,
        reasoning,
      }),
    }),
  );
}

export async function skipPrediction(
  versionId: string,
  strategyId: string,
): Promise<PredictionRow> {
  return jsonFrom(
    await apiFetch(
      apiUrl(`/api/experiment-versions/${versionId}/predictions/skip`),
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ strategy_id: strategyId }),
      },
    ),
  );
}

export async function listPredictions(
  versionId: string,
): Promise<{ predictions: PredictionRow[] }> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}/predictions`)),
  );
}

export async function predictionFeedback(
  versionId: string,
  strategyId: string,
): Promise<PredictionFeedback> {
  return jsonFrom(
    await apiFetch(
      apiUrl(
        `/api/experiment-versions/${versionId}/predictions/${strategyId}/feedback`,
      ),
    ),
  );
}

export async function executeRun(
  versionId: string,
  idempotencyKey?: string,
): Promise<RunOutcome> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}/runs`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ idempotency_key: idempotencyKey ?? null }),
    }),
  );
}

export async function listRuns(versionId: string): Promise<{ runs: ExperimentRun[] }> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-versions/${versionId}/runs`)),
  );
}

export async function compareVersions(versionIds: string[]): Promise<Record<string, unknown>> {
  return jsonFrom(
    await apiFetch(apiUrl("/api/experiments/compare"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version_ids: versionIds }),
    }),
  );
}

export async function exportRun(runId: string): Promise<FindingExport> {
  return jsonFrom(
    await apiFetch(apiUrl(`/api/experiment-runs/${runId}/export`)),
  );
}

async function jsonFrom<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = "";
    try {
      const body = await response.json();
      detail = body?.detail?.message || body?.detail || "";
    } catch {
      detail = "";
    }
    throw new Error(detail || `Request failed: ${response.status}`);
  }
  return (await response.json()) as T;
}

export const DEFAULT_SPEC: ExperimentSpec = {
  schema_version: "1.0",
  experiment_type: "repeated_probability",
  title: "低概率事件与学习反馈",
  question:
    "单次成功概率1%，尝试100次，至少成功一次的概率是多少？加入失败反馈后如何变化？",
  hypothesis: "在其他条件保持一致的情况下，固定的正向学习增量提高累计成功概率",
  assumptions: [
    "固定概率模型下各次尝试独立",
    "学习模型下概率按失败次数递增",
    "成功后停止本轮",
    "不考虑时间和资源成本",
  ],
  parameters: {
    initial_probability: 0.01,
    attempts: 100,
    simulations: 100000,
    seed: 42,
  },
  strategies: [
    { id: "fixed", learning_increment: 0.0, probability_cap: null },
    { id: "learning", learning_increment: 0.001, probability_cap: 0.1 },
  ],
};

export const MODEL_DISCLAIMER =
  "学习率是人为设置的参数，不是已被现实验证的规律；模拟结果不可直接升级为现实因果结论。";
