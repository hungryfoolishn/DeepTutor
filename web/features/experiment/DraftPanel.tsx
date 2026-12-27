'use client'

import { useEffect, useRef, useState } from 'react'
import { apiFetch, apiUrl } from '@/lib/api'
import type { ExperimentSpec } from '@/lib/experiment-api'

type Draft = {
  draft_id: string
  revision: number
  status: string
  model?: string
  feasibility?: string
  changes?: Record<string, [number | null, number | null]>
  requested_actions?: string[]
  values?: Record<string, number>
  sources?: Record<string, { source_text: string }>
  spec: ExperimentSpec
  pending_questions: { topic: string; question: string }[]
  provenance: Record<string, string>
}

const labels: Record<string, string> = {
  initial_probability: '初始成功率',
  attempts: '尝试次数',
  simulations: '模拟次数',
  seed: '随机种子',
  probability_cap: '概率上限',
  learning_increment: '每次失败后的增量',
  CONTEXT_INHERITED: '沿用上轮',
  MODEL_PROPOSED: '待确认',
  SYSTEM_DEFAULT: '系统默认',
  USER_EXPLICIT: '用户输入',
  RUN: '运行',
  FORK: '复制版本',
  REFERENCE: '引用版本',
  COMPARE: '比较',
  REVIEW: '审查假设',
  EXPORT: '导出',
  EXPLAIN: '解释',
  UNDO: '撤销',
  MISSING_PARAMETER: '待补充',
  AMBIGUOUS_PARAMETER: '待澄清',
  UNCONFIRMED_ASSUMPTION: '待确认假设',
  USER_CONFIRMED: '用户确认',
}

export function DraftPanel({
  onConfirm,
  version,
}: {
  onConfirm: (id: string) => Promise<void>
  version?: string
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [text, setText] = useState('')
  const [notice, setNotice] = useState('')
  const [llm, setLlm] = useState(false)
  const [busy, setBusy] = useState(true)
  const revision = useRef(0)
  const [semantic, setSemantic] = useState(false)
  const session = useRef('')
  const generation = useRef(0)
  useEffect(() => {
    const key = 'experiment.draft.' + (version || 'new')
    session.current = sessionStorage.getItem(key) || crypto.randomUUID()
    sessionStorage.setItem(key, session.current)
    const id = ++generation.current
    apiFetch(apiUrl('/api/experiments/drafts?session_id=' + encodeURIComponent(session.current)))
      .then(async r => {
        if (!r.ok) throw new Error()
        const { drafts, semantic, revision: current } = await r.json()
        if (id !== generation.current) return
        setSemantic(!!semantic)
        revision.current = current ?? 0
        if (id === generation.current)
          setDraft(
            drafts.find((d: Draft) =>
              ['DRAFT_READY', 'CLARIFICATION_REQUIRED'].includes(d.status)
            ) ?? null
          )
      })
      .catch(() => setNotice('草稿加载失败，请刷新重试'))
      .finally(() => {
        if (id === generation.current) setBusy(false)
      })
    return () => {
      generation.current++
    }
  }, [version])

  async function submit(action: 'message' | 'cancel' | 'confirm' | 'fork') {
    if (busy) return
    const id = ++generation.current
    setBusy(true)
    setNotice('')
    try {
      const path =
        action === 'message' || action === 'fork' ? action : draft?.draft_id + '/' + action
      const r = await apiFetch(apiUrl('/api/experiments/drafts/' + path), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: session.current,
          expect_revision: draft?.revision ?? revision.current,
          request_id: crypto.randomUUID(),
          text,
          use_llm: llm,
          version_id: version,
        }),
      })
      const data = await r.json()
      if (id !== generation.current) return
      if (!r.ok)
        throw new Error(r.status === 409 ? '草稿已变化，请刷新核对' : '请求失败，请检查输入')
      setDraft(data.draft ?? null)
      setText('')
      setNotice(data.message ?? '')
      if (action === 'confirm') await onConfirm(data.experiment.id)
    } catch (e) {
      setNotice(String(e))
    } finally {
      if (id === generation.current) setBusy(false)
    }
  }
  const learning = draft?.spec.strategies.find(s => s.id === 'learning')
  const values: Record<string, unknown> = {
    ...draft?.spec.parameters,
    learning_increment: learning?.learning_increment,
    probability_cap: learning?.probability_cap,
    ...draft?.values,
  }
  return (
    <section className="rounded-lg border p-4 text-sm">
      <h2 className="mb-2 font-medium">你想验证什么想法？</h2>
      {draft && (
        <div className="mb-3 space-y-2">
          <p>
            草稿 · 第 {draft.revision} 版 · {draft.spec.question}
          </p>
          {draft.model && (
            <p className="text-xs">
              {draft.model === 'learning' ? '固定概率与失败后线性学习对照' : '独立重复试验'} ·{' '}
              {labels[draft.feasibility ?? '']} · 仅用于模拟，不证明现实因果
            </p>
          )}
          <p>候选假设 · {draft.spec.hypothesis}</p>
          <p>{draft.spec.assumptions.join(' · ')}</p>
          <div className="grid gap-1 text-xs sm:grid-cols-2">
            {Object.entries(draft.provenance).map(([k, v]) => (
              <div
                key={k}
                className="rounded bg-[var(--muted)] p-2"
                title={draft.sources?.[k]?.source_text}
              >
                {labels[k] || k} {v === 'MODEL_PROPOSED' ? '待补充' : String(values[k] ?? '—')} ·{' '}
                {labels[v] || v}
              </div>
            ))}
          </div>
          {draft.changes && Object.keys(draft.changes).length > 0 && (
            <div className="rounded border p-2 text-xs">
              <b>本轮变更</b>
              {Object.entries(draft.changes).map(([k, [a, b]]) => (
                <p key={k}>
                  {labels[k]} {a ?? '未设置'} → {b ?? '已移除'}
                </p>
              ))}
              其他参数保持不变。实验条件已修改，需要重新确认。
            </div>
          )}
          {!!draft.requested_actions?.length && (
            <p>
              已识别请求 · {draft.requested_actions.map(a => labels[a]).join('、')}
              。尚未执行，请先确认条件并完成预测。
            </p>
          )}
          {draft.pending_questions.map(q => (
            <p className="text-amber-700" key={q.topic}>
              {q.question}
            </p>
          ))}
        </div>
      )}
      {semantic && version && !draft && (
        <p className="text-xs">可继续修改实验条件，或输入“恢复 V1”引用本会话已确认的版本。</p>
      )}
      <textarea
        className="min-h-16 w-full rounded border bg-transparent p-2"
        aria-label="实验想法"
        placeholder="例如，每次成功率 1%，尝试 100 次，至少成功一次的概率是多少？"
        value={text}
        disabled={busy}
        onChange={e => setText(e.target.value)}
      />
      <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
        <label>
          <input type="checkbox" checked={llm} onChange={e => setLlm(e.target.checked)} />{' '}
          使用真实模型
        </label>
        <button
          className="rounded border px-3 py-2"
          disabled={busy || !text.trim()}
          onClick={() => submit('message')}
        >
          {draft ? '补充条件' : '生成草稿'}
        </button>
        {!semantic && !draft && version && (
          <button disabled={busy} onClick={() => submit('fork')}>
            复制当前版本为草稿
          </button>
        )}
        {draft && (
          <button disabled={busy} onClick={() => submit('cancel')}>
            取消草稿
          </button>
        )}
        {draft?.status === 'DRAFT_READY' && (
          <button
            className="rounded bg-emerald-700 px-3 py-2 text-white"
            disabled={busy || !!text.trim()}
            onClick={() => submit('confirm')}
          >
            确认假设并创建实验
          </button>
        )}
      </div>
      <p role="status" className="mt-2 text-xs">
        {busy ? '正在处理…' : notice}
      </p>
    </section>
  )
}
