import {useState} from 'react'
import {useInfiniteQuery} from '@tanstack/react-query'
import {Link, useLocation} from 'react-router-dom'
import {analysisHistoryKey, getAnalysisHistory} from '../../api/projects'
import type {AnalysisHistoryItem, AnalysisHistoryMode} from '../../api/types'
import {Button, Card, EmptyState, Modal, Spinner} from '../../components/ui'
import {Icon} from '../../components/Icon'

const modes = {
  repository: ['仓库问答', 'chat', ''],
  impact: ['文件影响分析', 'branch', 'violet'],
  agent: ['智能体分析', 'spark', 'teal'],
} as const
const timestamp = new Intl.DateTimeFormat('zh-CN', {dateStyle: 'medium', timeStyle: 'short', hour12: false})

function AllHistory({projectId}: {projectId: string}) {
  const {search} = useLocation()
  return <Link className="textlink row" to={{pathname: '/projects/' + projectId + '/history', search}}>查看全部<Icon name="right" /></Link>
}

export function AnalysisHistory({projectId, recent, ask}: {
  projectId: string; recent?: boolean; ask?: (question: string) => void
}) {
  const [mode, setMode] = useState<AnalysisHistoryMode | 'all'>('all')
  const [term, setTerm] = useState('')
  const [detail, setDetail] = useState<AnalysisHistoryItem>()
  const [expanded, setExpanded] = useState(false)
  const history = useInfiniteQuery({
    queryKey: analysisHistoryKey(projectId),
    queryFn: ({pageParam}) => getAnalysisHistory(projectId, 20, pageParam),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => lastPage.has_more
      ? pages.reduce((count, page) => count + page.items.length, 0)
      : undefined,
  })
  const seen = new Set<string>()
  const items = (history.data?.pages.flatMap(page => page.items) ?? []).filter(item => {
    if (seen.has(item.id)) return false
    seen.add(item.id)
    return (mode === 'all' || item.mode === mode) &&
      (item.question + ' ' + item.answer).toLowerCase().includes(term.trim().toLowerCase())
  })
  return <Card className={recent ? 'history' : ''}>
    {recent ? <div className="heading"><h2><Icon name="history" />最近分析</h2><AllHistory projectId={projectId} /></div> :
      <div className="between wrap toolbar">
        <div className="segment">{(['all','repository','impact','agent'] as const).map(value =>
          <button key={value} aria-pressed={mode === value} className={mode === value ? 'chosen' : ''}
            onClick={() => setMode(value)}>{value === 'all' ? '全部' : modes[value][0]}</button>)}</div>
        <input type="search" aria-label="搜索问题或回答" placeholder="搜索问题或回答" value={term} onChange={e => setTerm(e.target.value)} />
      </div>}
    {history.isLoading && <Spinner label="正在加载历史记录…" />}
    {history.isError && <div role="alert" className="error">历史记录加载失败
      <Button variant="quiet" onClick={() => void history.refetch()}>重试</Button></div>}
    {history.isSuccess && !items.length && <EmptyState title={term || mode !== 'all' ? '已加载的记录中没有匹配结果' : '暂无分析历史'} />}
    <div>{(recent ? items.slice(0, 4) : items).map(item => {
      const [label, icon, color] = modes[item.mode]
      return <button key={item.id} className="hist" onClick={() => {setDetail(item); setExpanded(false)}}>
        <span className={'histIcon ' + color}><Icon name={icon} /></span>
        <span className="question clip">{item.question}</span>
        <span className={'tag ' + color}>{label}</span>
        <time className="small muted" dateTime={item.created_at}>{timestamp.format(new Date(item.created_at))}</time>
        <Icon name="right" />
      </button>
    })}</div>
    {!recent && history.hasNextPage && <div className="text-center mt-4">
      <p className="small muted">筛选和搜索仅针对已加载的记录。</p>
      <Button variant="quiet" disabled={history.isFetchingNextPage} onClick={() => void history.fetchNextPage()}>
        <Icon name="down" />{history.isFetchingNextPage ? '正在加载…' : '加载更多'}
      </Button>
    </div>}
    {detail && <Modal title="分析详情" wide onClose={() => setDetail(undefined)}>
      <div className="stack">
        <div className="between"><span className={'tag ' + modes[detail.mode][2]}>{modes[detail.mode][0]}</span>
          <small className="muted">{timestamp.format(new Date(detail.created_at))}</small></div>
        <section aria-label="我的提问"><h2 className="whitespace-pre-wrap">{detail.question}</h2></section>
        <section aria-label="PyCode 回答"><h3 className="row blue"><Icon name="spark" />PyCode 回答</h3>
          <p className="prose">{!expanded && detail.answer.length > 480 ? detail.answer.slice(0,480).trimEnd() + '…' : detail.answer}</p>
          {detail.answer.length > 480 && <Button variant="quiet" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? '收起回答' : '展开回答'}</Button>}
        </section>
        <div className="between wrap"><small className="muted">再次提问将使用当前选择的快照。</small>
          <Button variant="secondary" disabled={!ask} onClick={() => {setDetail(undefined); ask?.(detail.question)}}><Icon name="reload" />再次提问</Button>
        </div>
      </div>
    </Modal>}
  </Card>
}
