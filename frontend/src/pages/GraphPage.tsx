import { useEffect, useRef, useState, type FormEvent } from 'react'
import cytoscape from 'cytoscape'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router-dom'
import {Icon} from '../components/Icon'
import { queryGraph, type GraphSearch } from '../api/graph'
import type { GraphEdge, GraphNode, GraphResult } from '../api/types'
import {useProjectSpace} from './WorkspacePage'
import { Badge, Button, Card, EmptyState, ErrorState, Field, inputClass, SectionHeading, PageHeading, Spinner } from '../components/ui'

export function graphElements(graph: GraphResult): cytoscape.ElementDefinition[] {
  return [
    ...graph.nodes.map(node => ({data: {id: node.id, label: node.name, type: node.type, path: node.path}})),
    ...graph.edges.map((edge, index) => ({data: {id: `edge-${index}`, source: edge.source, target: edge.target, type: edge.type,
      resolution: edge.resolution ?? 'legacy', basis: edge.basis ?? 'legacy_graph_unverified'}})),
  ]
}

export function GraphKnowledgeSummary({graph}: {graph?: GraphResult}) {
  return <><p className="text-sm text-slate-400">图中关系来自静态分析，不保证实际运行时调用。虚线调用表示目标尚未确认。</p>
    {graph && (graph.graph_schema_version === 1 || (graph.graph_schema_version == null && graph.nodes.length > 0)) && <p role="status">旧版 Graph：保持可读，尚未获得新版作用域和调用点解析能力；不会自动原地升级。</p>}
    {graph?.graph_schema_version === 2 && !graph.graph_capabilities?.includes('import_bindings') && <p>此快照保留作用域和调用点信息，尚无跨模块绑定能力；不会自动原地升级。</p>}
    {graph?.graph_capabilities?.includes('import_bindings') && <p>跨模块关系沿快照内的导入声明解析；导入声明和实际符号引用分别记录，仍不保证运行时调用。</p>}
    {graph?.graph_schema_version === 3 && !graph.graph_capabilities?.includes('local_receiver_bindings') && <p>此快照尚无局部实例绑定能力；不会自动原地升级。</p>}
    {graph?.graph_capabilities?.includes('local_receiver_bindings') && <p>实例和方法关系来自受控静态绑定；复杂工厂、继承和动态修改可能仍无法确认。</p>}
    {graph && <div className="space-y-2 text-sm">
      <p>Graph Schema：{graph.graph_schema_version ?? '未提供'} · 能力：{graph.graph_capabilities?.join('、') || '该快照未提供能力信息'}</p>
      <p>结果截断：{graph.truncated ? '是' : '否'} · 省略 Call Site：{graph.call_sites_omitted ?? 0}</p>
      {graph.graph_warnings?.map((warning, index) => <p key={index} className="text-amber-200">Graph 警告：{warning}</p>)}
    </div>}</>
}

export const resolutionLabel = (value?: string | null) => ({static: '受控静态解析', declaration: '声明关系',
  legacy: '旧版关系，未经验证', unknown: '未知，目标未确认', ambiguous: '存在歧义，目标未确认',
  unresolved: '尚未解析'}[value ?? 'legacy'] ?? `未确认的解析状态（${value}）`)

export function GraphEdgeDetails({edge}: {edge: GraphEdge}) {
  return <div className="space-y-2 break-all text-sm">
    <p>Source：{edge.source}</p><p>Target：{edge.target}</p><p>Relation Type：{edge.type}</p>
    <p>Resolution：{resolutionLabel(edge.resolution)}（{edge.resolution ?? 'legacy'}）</p>
    <p>Basis：{edge.basis ?? '该快照未提供此类信息'}</p><p>Site ID：{edge.site_id ?? '该快照未提供此类信息'}</p>
    <p>文件路径：{edge.path ?? '该快照未提供此类信息'}</p><p>起止行号：{edge.start_line ?? '—'}–{edge.end_line ?? '—'}</p>
  </div>
}

export function GraphCallSites({graph}: {graph: GraphResult}) {
  const missing = '该快照未提供此类信息'
  return <Card><SectionHeading title="Call Site 详情" />
    {!graph.call_sites ? <p>{missing}</p> : graph.call_sites.length === 0 ? <p>当前局部查询没有 Call Site。</p> :
      graph.call_sites.map(site => <details key={site.id} className="my-3 break-all border-t border-slate-700 pt-3 text-sm">
        <summary>{site.path}:{site.start_line}–{site.end_line} · {site.id}</summary>
        <p>Caller：{site.caller_id}</p><p>Target：{site.target_id ?? '目标未解析'}</p>
        <p>Resolution：{resolutionLabel(site.resolution)}（{site.resolution}）</p><p>Basis：{site.basis}</p>
        <p>Candidate Count：{site.candidate_count}</p>
        <p>Binding Declarations：{site.binding_declarations?.join('、') || (site.binding_declarations ? '无' : missing)}</p>
        <p>Binding Chain Omitted：{site.binding_chain_omitted ?? missing}</p>
        <p>Flow Evidence：{site.flow_evidence?.join('、') || (site.flow_evidence ? '无' : missing)}</p>
        <p>Flow Evidence Omitted：{site.flow_evidence_omitted ?? missing}</p>
      </details>)}
    <p>另有 {graph.call_sites_omitted ?? 0} 个 Call Site 未展示。</p>
  </Card>
}

function GraphCanvas({result}: {result: GraphResult}) {
  const {ask} = useProjectSpace()
  const container = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState<GraphNode | null>(null)
  const [selectedEdge, setSelectedEdge] = useState<number | null>(null)
  useEffect(() => {
    setSelected(null); setSelectedEdge(null)
    if (!container.current || result.nodes.length === 0) return
    const element = container.current
    const graph = cytoscape({container: element, elements: graphElements(result),
      layout: {name: 'breadthfirst', animate: false, fit: true, padding: 30, spacingFactor: 1.25},
      style: [
        {selector: 'node', style: {label: 'data(label)', shape: 'round-rectangle',
          'font-size': 12, 'font-family': 'Consolas, monospace', 'text-valign': 'center',
          'text-max-width': '145px', 'text-wrap': 'ellipsis', 'border-width': 1.5,
          'border-color': '#7897f7', width: (node: cytoscape.NodeSingular) => Math.min(164, Math.max(72, String(node.data('label')).length * 7.5 + 24)), height: 38}},
        {selector: 'node[type = "file"]', style: {'border-color': '#20b090'}},
        {selector: 'node[type = "class"]', style: {'border-color': '#976bdf'}},
        {selector: 'node[type = "external"]', style: {'border-color': '#dc983a'}},
        {selector: 'edge', style: {width: 1.6, 'line-color': '#8495b6', 'target-arrow-color': '#8495b6',
          'target-arrow-shape': 'triangle', 'curve-style': 'bezier'}},
        {selector: 'edge[type = "unresolved_call"]', style: {'line-style': 'dashed', 'line-color': '#df962f'}},
        {selector: 'edge:selected', style: {'line-color': '#456aff', width: 3}},
        {selector: 'node:selected', style: {'border-width': 3, 'border-color': '#456aff'}},
      ]})
    function setTheme() {
      const css = getComputedStyle(element)
      graph.nodes().style({'background-color': css.getPropertyValue('--paper').trim(), color: css.getPropertyValue('--ink').trim()})
    }
    setTheme()
    const theme = new MutationObserver(setTheme)
    theme.observe(document.documentElement, {attributes: true, attributeFilter: ['class']})
    const size = new ResizeObserver(() => {graph.resize(); graph.fit(undefined, 30)})
    size.observe(element)
    graph.on('tap', 'node', event => {
      const id: string = event.target.id()
      setSelected(result.nodes.find(node => node.id === id) ?? null)
      setSelectedEdge(null)
    })
    graph.on('tap', 'edge', event => {
      setSelectedEdge(Number(String(event.target.id()).replace('edge-', ''))); setSelected(null)
    })
    return () => {size.disconnect(); theme.disconnect(); graph.destroy()}
  }, [result])
  return <div className="graph-grid"><div ref={container} aria-label="代码图谱" className="network" />
    <aside className="graph-details stack"><h3>节点与关系</h3>
    <Field label="选择关系"><select className={inputClass} value={selectedEdge ?? ''} onChange={event => {setSelected(null); setSelectedEdge(event.target.value === '' ? null : Number(event.target.value))}}><option value="">选择一条关系</option>{result.edges.map((edge, index) => <option key={index} value={index}>{edge.source} → {edge.target} · {edge.type}</option>)}</select></Field>
    {selectedEdge != null && result.edges[selectedEdge] ? <GraphEdgeDetails edge={result.edges[selectedEdge]} /> : selected ? <div className="space-y-3 break-words"><Badge>{selected.type}</Badge><p className="font-medium">{selected.name}</p><p className="text-slate-400">{selected.path ?? '外部节点 / 无仓库路径'}</p>{selected.start_line != null && <p>定义行 {selected.start_line}–{selected.end_line}</p>}<p className="font-mono text-xs text-slate-500">{selected.id}</p>
      <Button variant="secondary" disabled={!ask} onClick={() => ask?.('请解释 ' + selected.name + ' 的职责和调用关系。', selected.type === 'file' ? selected.path ?? selected.name : selected.name)}>
        <Icon name="spark" />分析此符号</Button></div> : <p className="text-slate-400">选择节点或关系后可查看详情。</p>}</aside></div>
}

export function GraphPage() {
  const {project, selection} = useProjectSpace()
  const projectId = project.id
  const {search: params} = useLocation()
  const [mode, setMode] = useState<'q'|'file_path'>('q')
  const [input, setInput] = useState('')
  const [nodeType, setNodeType] = useState('')
  const [submitted, setSubmitted] = useState<{projectId: string; snapshotId: string; search: GraphSearch} | null>(null)
  const {snapshotId, ready} = selection
  const search = submitted?.projectId === projectId && submitted.snapshotId === snapshotId ? submitted.search : null
  const graph = useQuery({queryKey: ['graph', projectId, snapshotId, search],
    queryFn: () => queryGraph(projectId, snapshotId!, search!), enabled: ready && !!search})
  function submit(event: FormEvent) {
    event.preventDefault()
    const value = input.trim()
    if (!value || !ready || !snapshotId) return
    setSubmitted({projectId, snapshotId, search: {[mode]: value, ...(nodeType ? {node_type: nodeType} : {}), limit: 100}})
  }
  const data = ready && graph.data?.snapshot_id === snapshotId ? graph.data : undefined
  return <>
    <PageHeading title="代码图谱" subtitle={project.name + ' · 按符号或路径探索局部静态关系。'} />
    <div className="stack">
      {!ready && <div className="notice between wrap">
        {snapshotId ? '所选快照尚未就绪，暂不能查询图谱。' : '暂无代码图谱，请先构建仓库索引。'}
        <Link className="btn" to={{pathname: '/projects/' + projectId + '/index', search: params}}>查看索引</Link>
      </div>}
      {snapshotId && <Card><form onSubmit={submit} className="graphform">
        <select aria-label="搜索方式" value={mode} onChange={e => {setMode(e.target.value as 'q'|'file_path'); setSubmitted(null)}}>
          <option value="q">符号或文件</option><option value="file_path">精确文件路径</option>
        </select>
        <input className="query" aria-label={mode === 'q' ? '搜索符号或文件' : '文件路径'} value={input} required
          onChange={e => setInput(e.target.value)} placeholder={mode === 'q' ? '输入符号或文件名，例如 main' : 'src/main.py'} />
        <select aria-label="节点类型" value={nodeType} onChange={e => setNodeType(e.target.value)}>
          <option value="">全部类型</option><option value="file">文件</option><option value="class">类</option>
          <option value="function">函数</option><option value="method">方法</option>
        </select>
        <Button type="submit" disabled={!ready || graph.isFetching}><Icon name="search" />搜索图谱</Button>
      </form></Card>}
      {ready && !search && <Card><EmptyState title="搜索后查看图谱" detail="按需加载局部图谱，最多返回 100 个节点。" /></Card>}
      {graph.isLoading && <Spinner label="正在加载局部图谱…" />}
      {graph.error && <ErrorState error={graph.error} />}
      {graph.data && !data && ready && <p role="alert" className="notice">图谱与所选快照不一致，请重新查询。</p>}
      {data && <><Card>
        <SectionHeading title="局部图谱" subtitle={data.nodes.length + ' 个节点 · ' + data.edges.length + ' 条边'} />
        {data.truncated && <p className="notice mb-3">结果已截断，请缩小搜索范围。</p>}
        {data.nodes.length ? <GraphCanvas result={data} /> : <EmptyState title="没有图谱结果" />}
        <div className="mt-4 space-y-2"><GraphKnowledgeSummary graph={data} /></div>
      </Card><GraphCallSites graph={data} /></>}
    </div>
  </>
}
