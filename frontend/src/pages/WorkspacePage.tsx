import {useEffect, useRef, useState} from 'react'
import {Link, useLocation, useNavigate, useOutlet, useOutletContext, useParams, useSearchParams} from 'react-router-dom'
import {useQuery} from '@tanstack/react-query'
import {getProject} from '../api/projects'
import type {Project} from '../api/types'
import {getAgentRun} from '../api/agentRuns'
import {useSnapshotSelection} from '../features/projects/useSnapshotSelection'
import {SemanticIndexDetails} from '../features/projects/SemanticIndexDetails'
import {useIndexTask} from '../features/projects/useIndexTask'
import {AgentPanel, type Draft} from '../features/agent/AgentPanel'
import {TracePanel} from '../features/trace/TracePanel'
import {AnalysisHistory} from '../features/history/AnalysisHistory'
import {AppShell} from '../components/AppShell'
import {Button, Card, EmptyState, ErrorState, Modal, PageHeading, Spinner, StatusBadge} from '../components/ui'
import {Icon} from '../components/Icon'
import {useLifecycle} from './ProjectsPage'
import illustration from '../assets/repository.svg'

type Selection = ReturnType<typeof useSnapshotSelection>
type ProjectSpace = {
  project: Project
  selection: Selection
  index: ReturnType<typeof useIndexTask>
  ask?: (question?: string, target?: string) => void
}

export const useProjectSpace = () => useOutletContext<ProjectSpace>()

export function WorkspacePage() {
  const {projectId = ''} = useParams()
  const project = useQuery({queryKey: ['project', projectId], queryFn: () => getProject(projectId),
    refetchInterval: query => ['preparing', 'indexing'].includes(query.state.data?.status ?? '') ? 2000 : false})
  if (project.error) return <AppShell><ErrorState error={project.error} /></AppShell>
  if (!project.data) return <AppShell><Spinner label="正在加载工作台…" /></AppShell>
  return <ProjectLayout key={projectId} project={project.data} />
}

function ProjectLayout({project}: {project: Project}) {
  const [picker, setPicker] = useState(false)
  const [draft, setDraft] = useState<Draft>({input: '', target: ''})
  const [params, setParams] = useSearchParams()
  const runId = params.get('runId')
  const navigate = useNavigate()
  const {pathname, search} = useLocation()
  const base = '/projects/' + project.id
  const index = useIndexTask(project.id)
  const selection = useSnapshotSelection(project.id, project.current_snapshot_id)
  const {snapshot, snapshots, snapshotId, ready} = selection
  const {mutation, update} = useLifecycle()
  const {data} = snapshot
  const selected = data?.project_id === project.id && data?.id === snapshotId ? data : undefined
  const historical = !!snapshotId && snapshotId !== project.current_snapshot_id
  const result = useRef<HTMLDivElement>(null)
  const [dismissedTask, setDismissedTask] = useState<string | null>(null)
  const completed = index.task.data?.status === 'completed'
  useEffect(() => {
    if (!completed || !index.taskId) return
    const timer = setTimeout(() => setDismissedTask(index.taskId), 3500)
    return () => clearTimeout(timer)
  }, [completed, index.taskId])
  const run = useQuery({queryKey: ['run', runId], queryFn: () => getAgentRun(runId!), retry: false,
    enabled: !!runId && pathname !== base,
    refetchInterval: query => pathname !== base && ['queued','running'].includes(query.state.data?.status ?? '') ? 4000 : false})
  const canAsk = !project.archived_at && ready && (!runId || (!run.isPending && !['queued','running'].includes(run.data?.status ?? '')))
  function setRun(id?: string) {
    setParams(previous => {
      const next = new URLSearchParams(previous)
      if (id) next.set('runId', id)
      else next.delete('runId')
      return next
    })
  }
  function ask(input = '', target = '') {
    const next = new URLSearchParams(params)
    next.delete('runId')
    setDraft({input, target})
    navigate({pathname: base, search: next.toString()})
    requestAnimationFrame(() => document.getElementById('question')?.focus())
  }
  const context: ProjectSpace = {project, selection, index, ask: canAsk ? ask : undefined}
  const child = useOutlet(context)
  useEffect(() => {
    if (runId) result.current?.scrollIntoView?.({block: 'nearest'})
  }, [runId])
  const toggle = (snapshotId || snapshots.data?.snapshots?.length) ? <>
    <button className="btn snapshot mini" aria-label="切换快照" onClick={() => setPicker(true)}>
      <Icon name="layers" />{historical ? '历史快照' : snapshotId ? '当前快照' : '选择快照'}
      <span className="mono">{selected?.commit_sha.slice(0, 7) ?? snapshotId?.slice(0, 8)}</span><Icon name="down" />
    </button><i className="divider" />
  </> : null
  return <AppShell current={project} picker={toggle}>
    {picker && <Modal title="切换快照" onClose={() => setPicker(false)}>
      <SnapshotList project={project} selection={selection} close={() => setPicker(false)} />
      <p className="small muted my-4">所选版本用于新问题和图谱查询，已有回答仍绑定提交时的快照。</p>
      <Link className="btn" to={{pathname: base + '/index', search}} onClick={() => setPicker(false)}><Icon name="layers" />管理快照与索引</Link>
    </Modal>}
    {project.archived_at && <div className="notice between wrap mb-4" role="status">项目已归档，只读。恢复后可新建索引和分析。
      <Button variant="secondary" disabled={mutation.isPending} onClick={() => update(project)}>恢复项目</Button>
    </div>}
    {mutation.error && <ErrorState error={mutation.error} />}
    {snapshot.error && <ErrorState error={snapshot.error} />}
    {data && !selected && <div role="alert" className="note bad">快照与当前项目不匹配，已禁用依赖此快照的操作。</div>}
    {child ?? <div className="stack">
      <section className="hero">
        <div className="heroText">
          <div className="row wrap gap16"><h1 className="clip" title={project.name}>{project.name}</h1>
            <StatusBadge status={historical && selected ? selected.status : project.status} /></div>
          <div className="row repo"><Icon name="git" /><span className="clip" title={project.repo_url}>{project.repo_url}</span>
            <i className="divider" /><Icon name="branch" /><span className="clip">{project.branch ?? '默认分支'}</span></div>
          <div className="row stats">
            <div className="metric"><Icon name="file" /><b>{selected?.file_count?.toLocaleString() ?? '—'}</b>文件</div>
            <i className="divider" /><div className="metric"><Icon name="nodes" /><b>{selected?.node_count?.toLocaleString() ?? '—'}</b>节点</div>
            <i className="divider" /><div className="metric"><Icon name="edge" /><b>{selected?.edge_count?.toLocaleString() ?? '—'}</b>关系</div>
          </div>
        </div>
        <div className="art"><img src={illustration} alt="" /></div>
      </section>
      {snapshot.isLoading && <Spinner label="正在加载快照…" />}
      {(!snapshotId || !ready || project.status === 'failed' || !!index.taskError || (index.taskId && !completed))
        ? <IndexControls {...context} />
        : completed && index.taskId !== dismissedTask && <div className="note teal" role="status">索引已就绪。</div>}
      <AgentPanel projectId={project.id} snapshotId={snapshotId} draft={draft} onDraft={setDraft}
        disabledReason={project.archived_at ? '项目已归档，恢复后可新建分析。' : !ready ? '选中快照尚未就绪，暂不能提交分析。' : undefined}
        runId={runId} onRun={setRun} onClearRun={() => setRun()} />
      {runId && <div ref={result}><TracePanel key={runId} projectId={project.id} runId={runId} onNew={context.ask} /></div>}
      <AnalysisHistory projectId={project.id} recent ask={context.ask} />
    </div>}
  </AppShell>
}

function SnapshotList({project, selection, close}: {project: Project; selection: Selection; close?: () => void}) {
  const {snapshots, selectSnapshot, snapshotId} = selection
  const rows = snapshots.data?.snapshots.filter(item => item.project_id === project.id) ?? []
  const ids = [...new Set([project.current_snapshot_id, ...rows.map(row => row.id)])]
  return <>
    {snapshots.isLoading && <Spinner />}
    {snapshots.error && <ErrorState error={snapshots.error} />}
    {!rows.length && !project.current_snapshot_id && snapshots.isSuccess && <EmptyState title="暂无快照" />}
    {ids.map(id => {
      if (!id) return null
      const item = rows.find(row => row.id === id)
      const chosen = id === snapshotId
      return <button key={id} className={'pick ' + (chosen ? 'chosen' : '')} aria-pressed={chosen}
        aria-label={'查看快照 ' + id.slice(0,8)} onClick={() => {selectSnapshot(id); close?.()}}>
        <Icon name="layers" /><span className="grow">
          <b>{id === project.current_snapshot_id ? '当前快照' : '历史快照'} · {item?.commit_sha.slice(0, 12) ?? id.slice(0,8)}</b>
          <small>{id.slice(0, 8)}　{item && new Date(item.created_at).toLocaleString('zh-CN')}</small>
        </span>{item && item.status !== 'ready' && <StatusBadge status={item.status} />}{chosen && <Icon name="check" />}
      </button>
    })}
  </>
}

function IndexControls({project, index}: ProjectSpace) {
  const status = index.task.data?.status
  const busy = status === 'running' || status === 'queued' || index.start.isPending ||
    index.task.isLoading || index.canRecheck || ['preparing','indexing'].includes(project.status)
  return <Card className="stack">
    <div className="between wrap">
      <div><h3>{project.current_snapshot_id ? '仓库索引' : '构建索引后即可开始分析'}</h3>
        {status === 'queued' && <p role="status">索引任务已排队，正在等待 Worker。</p>}
        {status === 'running' && <Spinner label="正在索引仓库…" />}
        {status === 'completed' && <p className="good" role="status">索引已就绪。</p>}
        {status === 'failed' && <p className="error">{index.task.data?.error_code} · {index.task.data?.error_message}</p>}
        {!status && project.last_error && <p className="error">{project.last_error}</p>}
      </div>
      <Button disabled={!!project.archived_at || busy} onClick={() => index.start.mutate()}>
        <Icon name="reload" />{index.start.isPending ? '正在提交…' : project.current_snapshot_id ? '重新构建索引' : '构建索引'}
      </Button>
    </div>
    {busy && !index.canRecheck && <div className="progress"><div /></div>}
    {index.taskError != null && <ErrorState error={index.taskError} />}
    {index.invalidTaskError != null && <p>已清除失效的索引任务记录，可以重新构建索引。</p>}
    {index.canRecheck && <Button variant="secondary" disabled={index.task.isFetching} onClick={index.recheck}>重新检查索引任务</Button>}
    {index.start.error && <ErrorState error={index.start.error} />}
  </Card>
}

export function IndexPage() {
  const space = useProjectSpace()
  const {project, selection} = space
  const {snapshot, snapshotId} = selection
  const current = snapshot.data?.project_id === project.id && snapshot.data.id === snapshotId ? snapshot.data : undefined
  const {search} = useLocation()
  return <>
    <PageHeading title="快照与索引" subtitle={project.name + ' · ' + (project.branch ?? '仓库默认分支')} />
    <div className="stack">
      <IndexControls {...space} />
      <div className="grid2">
        <Card>{snapshot.isLoading && <Spinner />}{!snapshotId && <EmptyState title="尚未索引" />}
          {current && <>
            <div className="heading"><h2>{current.id === project.current_snapshot_id ? '当前快照' : '历史快照'}</h2><StatusBadge status={current.status} /></div>
            <div className="info">
              <span>快照 ID</span><span>{current.id}</span>
              <span>Commit</span><span>{current.commit_sha}</span>
              <span>创建时间</span><span>{new Date(current.created_at).toLocaleString('zh-CN')}</span>
              <span>仓库统计</span><span>{current.file_count ?? '—'} 个文件 · {current.node_count ?? '—'} 个节点 · {current.edge_count ?? '—'} 条边</span>
            </div>
            {current.error_message && <p className="error">{current.error_message}</p>}
            <Link className="btn" to={{pathname: '/projects/' + project.id + '/graph', search}}><Icon name="graph" />查看此快照的图谱</Link>
            <SemanticIndexDetails value={current.semantic_index} />
          </>}
        </Card>
        <Card><h2 className="mb-3">最近快照</h2><SnapshotList project={project} selection={selection} /></Card>
      </div>
    </div>
  </>
}
