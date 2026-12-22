import {useRef, useState} from 'react'
import {Link} from 'react-router-dom'
import {useMutation, useQuery, useQueryClient} from '@tanstack/react-query'
import {archiveProject, restoreProject, type ArchiveStatus} from '../api/projects'
import type {Project} from '../api/types'
import {projectList} from '../components/AppShell'
import {Button, Card, EmptyState, ErrorState, Modal, PageHeading, Spinner, StatusBadge} from '../components/ui'
import {Icon, ProjectTile} from '../components/Icon'

export function useLifecycle() {
  const client = useQueryClient()
  const lock = useRef(false)
  const mutation = useMutation({
    mutationFn: (project: Project) => project.archived_at ? restoreProject(project.id) : archiveProject(project.id),
    onSuccess: async project => {
      client.setQueryData(['project', project.id], project)
      await Promise.all([client.invalidateQueries({queryKey: ['projects']}),
        client.invalidateQueries({queryKey: ['project', project.id]})])
    },
    onSettled: () => {lock.current = false},
  })
  const update = (project: Project) => {
    if (lock.current) return
    lock.current = true
    mutation.mutate(project)
  }
  return {mutation, update}
}

export function ProjectsPage() {
  const [offset, setOffset] = useState(0)
  const [status, setStatus] = useState<Exclude<ArchiveStatus,'all'>>('active')
  const [term, setTerm] = useState('')
  const [confirm, setConfirm] = useState<Project>()
  const {mutation, update} = useLifecycle()
  const {data, isLoading, error} = useQuery(projectList(status, offset))
  const results = data?.projects.filter(item =>
    (item.name + ' ' + item.repo_url).toLowerCase().includes(term.trim().toLowerCase())) ?? []
  return <>
    <PageHeading title="项目管理" subtitle="选择一个项目，进入它的项目空间。">
      <Link to="/projects/new" className="primary"><Icon name="plus" />创建项目</Link>
    </PageHeading>
    <Card>
      <div className="between wrap toolbar">
        <div className="segment">{(['active','archived'] as const).map(value =>
          <button key={value} disabled={mutation.isPending} className={status === value ? 'chosen' : ''}
            aria-pressed={status === value} onClick={() => {
              setStatus(value); setOffset(0); setTerm(''); mutation.reset()
            }}>{value === 'active' ? '正常项目' : '已归档项目'}</button>)}</div>
        <input type="search" aria-label="搜索项目名称或仓库" placeholder={offset || data?.has_more ? '搜索本页项目名称或仓库' : '搜索项目名称或仓库'}
          value={term} onChange={e => setTerm(e.target.value)} />
      </div>
      {mutation.error && <ErrorState error={mutation.error} />}
      {mutation.isSuccess && <p role="status" className="good small">项目状态已更新。</p>}
      {isLoading && <Spinner label="正在加载项目…" />}
      {error && <ErrorState error={error} />}
      {data && !results.length && <EmptyState title={term ? '暂无匹配项目' : offset ? '没有更多项目' : '暂无项目'}
        detail={status === 'active' && !offset && !term ? '创建项目后即可开始分析仓库。' : undefined} />}
      {results.map(item => <div className="row listrow gap16" key={item.id}>
        <Link className="project-link grow" to={'/projects/' + item.id}>
          <ProjectTile name={item.name} />
          <div className="grow"><h2 className="clip" title={item.name}>{item.name}</h2>
            <small className="clip" title={item.repo_url}>{item.repo_url}</small>
            {item.archived_at && <small>已归档 · 只读</small>}</div>
          <span className="clip hideSmall small sub max-w-32" title={item.branch ?? ''}>{item.branch ?? '默认分支'}</span>
          <StatusBadge status={item.status} />
          <span className="hideSmall small muted">{item.archived_at ? '归档于 ' : '更新于 '}
            {new Date(item.archived_at ?? item.updated_at).toLocaleDateString('zh-CN')}</span>
          <span className="row gap6 enter">进入项目<Icon name="right" /></span>
        </Link>
        <Button variant="secondary" disabled={mutation.isPending} onClick={() => setConfirm(item)}>
          {mutation.isPending && mutation.variables?.id === item.id ? '正在更新…' : item.archived_at ? '恢复项目' : '归档项目'}
        </Button>
      </div>)}
      {data && (offset > 0 || data.has_more) && <div className="between">
        <Button variant="secondary" disabled={!offset} onClick={() => setOffset(offset-50)}>上一页</Button>
        <Button variant="secondary" disabled={!data.has_more} onClick={() => setOffset(offset+50)}>下一页</Button>
      </div>}
    </Card>
    {confirm && <Modal title={confirm.archived_at ? '恢复项目' : '归档项目'} onClose={() => setConfirm(undefined)}>
      <div className="stack"><p>{confirm.name}{confirm.archived_at ? ' 恢复后可重新构建索引和提交分析。' : ' 归档后仍可查看历史、快照与图谱，恢复后可以继续分析。'}</p>
        <div className="between"><Button variant="secondary" onClick={() => setConfirm(undefined)}>取消</Button>
          <Button onClick={() => {update(confirm); setConfirm(undefined)}}>{confirm.archived_at ? '确认恢复' : '确认归档'}</Button>
        </div>
      </div>
    </Modal>}
  </>
}
