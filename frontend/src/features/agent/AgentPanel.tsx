import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { analysisHistoryKey } from '../../api/projects'
import { getAgentRun } from '../../api/agentRuns'
import { submitQuestion } from '../../api/questions'
import { Button, Card, ErrorState, Modal, Spinner } from '../../components/ui'
import {Icon} from '../../components/Icon'
import { statusLabel } from '../../presentation'
import { ApiError } from '../../api/client'

export function validTarget(value: string) {
  return value.length <= 200 && !/^[\\/]|[:\\\u0000-\u001f\u007f]/.test(value) &&
    !value.split('/').some(part => part === '..' || part === '.' || part === '')
}

export type Draft = {input: string; target: string}
const suggestions = [
  ['box', '梳理项目架构', '这个项目的核心架构是怎样的？请说明各模块的职责和依赖关系。'],
  ['branch', '分析变更影响', '修改这个文件会影响哪些模块？请列出调用方和需要验证的测试。'],
  ['graph', '追踪调用链', '请从项目入口开始，追踪核心功能的完整调用链。'],
] as const

export function AgentPanel({projectId, snapshotId, disabledReason, runId = null, onRun, onClearRun, draft, onDraft}: {
  draft?: Draft; onDraft?: (next: Draft) => void
  projectId: string; snapshotId?: string | null; disabledReason?: string; runId?: string | null; onRun: (runId: string) => void;
  onClearRun?: () => void
}) {
  const client = useQueryClient()
  const [local, setLocal] = useState<Draft>({input: '', target: ''})
  const {input, target} = draft ?? local
  const change = onDraft ?? setLocal
  const [showTarget, setShowTarget] = useState(false)
  const [help, setHelp] = useState(false)
  const targetField = useRef<HTMLInputElement>(null)
  const questionField = useRef<HTMLTextAreaElement>(null)
  const expanded = showTarget || !!target
  const [validation, setValidation] = useState<unknown>(null)
  const [submitting, setSubmitting] = useState(false)
  const lock = useRef(false)
  const submittedRun = useRef<string | null>(null)
  const attempt = useRef<{projectId: string; question: string; target?: string; snapshot_id?: string; key: string} | null>(null)
  const run = useQuery({queryKey: ['run', runId], queryFn: () => getAgentRun(runId!), enabled: !!runId, retry: false})
  const loadingRun = !!runId && run.isPending
  const belongs = run.data?.project_id === projectId
  const active = !!runId && belongs && (run.data?.status === 'queued' || run.data?.status === 'running')
  const mismatch = !!runId && !!run.data && !belongs
  useEffect(() => {
    if (runId && submittedRun.current === runId) {
      lock.current = false; submittedRun.current = null; setSubmitting(false)
    }
  }, [runId])
  useEffect(() => {
    if (belongs && run.data?.status === 'completed' && run.data.result != null)
      void client.invalidateQueries({queryKey: analysisHistoryKey(projectId)})
  }, [projectId, client, belongs, run.data?.result, run.data?.status])
  const mutation = useMutation({mutationFn: ({question, key, target, snapshot_id}: {question: string; key: string; target?: string; snapshot_id?: string}) =>
    submitQuestion(projectId, question, key, {...(target ? {target} : {}), ...(snapshot_id ? {snapshot_id} : {})}),
    onSuccess: result => {attempt.current = null; submittedRun.current = result.run_id; onRun(result.run_id)},
    onError: () => {lock.current = false; setSubmitting(false)},
  })
  function submit(event: FormEvent) {
    event.preventDefault()
    const question = input.trim()
    if (!question || disabledReason || lock.current || loadingRun || active || mutation.isPending) return
    const selectedTarget = target.trim() || undefined
    setValidation(null)
    if (selectedTarget && !validTarget(selectedTarget)) {
      setValidation(new ApiError(null, 'invalid_target', '分析目标须为仓库相对路径或符号，不能包含绝对路径、反斜杠或上级目录。'))
      return
    }
    lock.current = true; setSubmitting(true)
    if (attempt.current?.projectId !== projectId || attempt.current.question !== question ||
      attempt.current.target !== selectedTarget || attempt.current.snapshot_id !== (snapshotId ?? undefined))
      attempt.current = {projectId, question, target: selectedTarget, snapshot_id: snapshotId ?? undefined, key: crypto.randomUUID()}
    mutation.mutate(attempt.current)
  }
  const locked = !!disabledReason || submitting || loadingRun || active
  function toggleTarget(open: boolean) {
    setShowTarget(open)
    setValidation(null)
    if (!open) change({input, target: ''})
    else requestAnimationFrame(() => targetField.current?.focus())
  }
  return <Card>
    <div className="heading"><h2><Icon name="spark" />智能分析</h2>
      <button className="mini muted small" onClick={() => setHelp(true)}>自动选择分析方式<Icon name="info" /></button>
    </div>
    <form onSubmit={submit} className="composer">
      <textarea id="question" ref={questionField} aria-label="提问" maxLength={8000} required value={input}
        placeholder="关于这个仓库，你想了解什么？" onChange={e => change({input: e.target.value, target})}
        onKeyDown={e => {
          if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
            e.preventDefault()
            e.currentTarget.form?.requestSubmit()
          }
        }} />
      {expanded && <div className="targetField">
        <input aria-label="分析目标（可选）" ref={targetField} maxLength={200} value={target}
          placeholder="输入仓库相对路径或符号，例如 src/main.py"
          onChange={e => {setValidation(null); change({input, target: e.target.value})}} />
      </div>}
      <div className="between">
        <button type="button" className="target" aria-expanded={expanded} onClick={() => toggleTarget(!expanded)}>
          <Icon name="target" /><span className="clip">{expanded ? '移除目标' : '指定分析目标'}</span><Icon name={expanded ? 'close' : 'plus'} />
        </button>
        <div className="row gap16"><span className="muted small hideSmall">Ctrl + Enter</span>
          <Button type="submit" disabled={locked || !input.trim()}><Icon name="send" />
            {submitting ? '正在提交…' : loadingRun ? '正在检查分析…' : active ? '分析进行中' : '开始分析'}
          </Button>
        </div>
      </div>
    </form>
    <div className="row suggestions wrap"><span className="muted hideSmall">试试这些</span>
      {suggestions.map(([icon, label, prompt]) => <button key={label} className="chip" disabled={locked}
        onClick={() => {
          change({input: prompt, target})
          if (icon === 'branch') toggleTarget(true)
          else questionField.current?.focus()
        }}><Icon name={icon} />{label}</button>)}
    </div>
    <div className="feedback space-y-2">
      {disabledReason && <p role="status" className="muted">{disabledReason}</p>}
      {validation != null && <ErrorState error={validation} />}
      {mutation.error && <ErrorState error={mutation.error} />}
      {submitting && <Spinner label="正在提交分析…" />}
      {loadingRun && <Spinner label="正在检查当前分析状态…" />}
      {active && <p role="status">当前分析状态：{statusLabel(run.data?.status ?? 'running')}。请等待本次分析结束后再提交。</p>}
      {run.error && <ErrorState error={run.error} />}
      {mismatch && <ErrorState error={new ApiError(null, 'run_project_mismatch', '该运行记录不属于当前项目，请清除当前 Run 选择。')} />}
      {runId && run.isError && <Button variant="secondary" disabled={run.isFetching} onClick={() => void run.refetch()}>重新检查 Run</Button>}
      {runId && onClearRun && (loadingRun || run.isError || mismatch) && <Button variant="quiet" onClick={onClearRun}>清除当前 Run 选择</Button>}
    </div>
    {help && <Modal title="自动选择分析方式" onClose={() => setHelp(false)}>
      <div className="stack"><p>系统结合问题意图和可用的代码证据选择快速回答或智能体分析。可指定仓库相对路径或符号来缩小范围。</p>
        <p className="note">首轮证据不足时，可在同一快照上升级为智能体分析。执行方式和预检结果随运行展示。</p>
        <Button onClick={() => setHelp(false)}>知道了</Button>
      </div>
    </Modal>}
  </Card>
}
