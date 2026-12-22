import {useContext, useEffect, useState, type ReactNode} from 'react'
import {Link, NavLink, useLocation} from 'react-router-dom'
import {queryOptions, useQuery} from '@tanstack/react-query'
import {AccountContext} from '../auth/AuthGate'
import {clearSession} from '../auth/session'
import {listProjects} from '../api/projects'
import type {Project} from '../api/types'
import {Button, Modal} from './ui'
import {Icon, Logo, ProjectTile} from './Icon'

export const projectList = (status: 'active'|'archived' = 'active', offset = 0) => queryOptions({
  queryKey: ['projects', status, offset],
  queryFn: () => listProjects(50, offset, status),
  staleTime: 15000,
  refetchInterval: query =>
    query.state.data?.projects?.some(p => ['preparing', 'indexing'].includes(p.status)) ? 3000 : false,
})

export function AccountButton() {
  const name = useContext(AccountContext)
  return <button className="user" onClick={clearSession} aria-label="退出登录" title="退出登录">
    <span className="avatar">{name.slice(0,2).toUpperCase()}</span>
    <span className="grow clip">{name}<small>退出登录</small></span><Icon name="signout" />
  </button>
}

function ProjectRail({current, help, close}: {current?: Project; help: () => void; close: () => void}) {
  const list = useQuery(projectList())
  const projects = list.data?.projects ?? []
  const currentMissing = current && !projects.some(item => item.id === current.id)
  function entry(item: Project) {
    const active = item.id === current?.id
    return <Link to={'/projects/' + item.id + (active ? locationSearch : '')} key={item.id}
      className={'navbtn projectbtn' + (active ? ' active' : '')}
      aria-current={active ? 'location' : undefined} title={item.name} onClick={close}>
      <ProjectTile name={item.name} /><span className="clip">{item.name}</span>{active && <Icon name="right" />}
    </Link>
  }
  const {search: locationSearch} = useLocation()
  return <aside className="rail" aria-label="项目导航">
    <Link to="/" className="brand" onClick={close}><Logo />PyCode</Link>
    <Link to="/" className={'navbtn' + (!current ? ' active' : '')} onClick={close}><Icon name="folder" />项目管理</Link>
    <div className="sideborder" />
    <div className="sidecap">我的项目<Link to="/projects/new" onClick={close} title="创建项目" aria-label="添加项目"><Icon name="plus" /></Link></div>
    <nav className="projectlist" aria-label="选择项目">
      {currentMissing && !current.archived_at && entry(current)}
      {projects.map(entry)}
      {list.isError && <button className="sideempty" onClick={() => void list.refetch()}>加载失败，点此重试</button>}
      {list.isSuccess && !projects.length && !currentMissing && <p className="sideempty">暂无正常项目</p>}
      {list.data?.has_more && <Link className="navbtn" to="/" onClick={close}>查看全部项目</Link>}
      {currentMissing && current.archived_at && <><div className="sidecap">已归档 · 只读</div>{entry(current)}</>}
    </nav>
    <div className="sidefill" />
    <button className="navbtn sidehelp" onClick={help}><Icon name="book" />使用指南</button>
    <div className="sideborder" /><AccountButton />
  </aside>
}

const views = [['', '分析工作台', 'grid'], ['graph', '代码图谱', 'graph'],
  ['history', '分析历史', 'history'], ['index', '快照与索引', 'layers']] as const

export function AppShell({current, picker, children}: {current?: Project; picker?: ReactNode; children: ReactNode}) {
  const [mobile, setMobile] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  const [help, setHelp] = useState(false)
  const [dark, setDark] = useState(() => localStorage.getItem('pycode-theme') === 'dark')
  const {search, pathname} = useLocation()
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('pycode-theme', dark ? 'dark' : 'light')
  }, [dark])
  useEffect(() => {
    setMobile(false)
    if (window.scrollY) window.scrollTo(0, 0)
    document.title = current ? current.name + ' · PyCode' : '项目管理 · PyCode'
  }, [pathname, current?.name])
  useEffect(() => {
    if (!mobile) return
    const escape = (e: KeyboardEvent) => {if (e.key === 'Escape') setMobile(false)}
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [mobile])
  const openHelp = () => {setMobile(false); setHelp(true)}
  return <div className={(mobile ? 'mobile ' : '') + (collapsed ? 'collapsed' : '')}>
    <ProjectRail current={current} help={openHelp} close={() => setMobile(false)} />
    <button className="shade" aria-label="收起导航" onClick={() => setMobile(false)} />
    <div className="app-main">
      <div className={current ? 'spacebar' : undefined}>
        <header>
          <div className="row breadcrumb">
            <button className="icon" aria-label="切换导航" onClick={() => matchMedia('(max-width:900px)').matches ? setMobile(!mobile) : setCollapsed(!collapsed)}><Icon name="sidebar" /></button>
            <i className="divider hideSmall" />
            {current ? <><span className="row hideSmall"><Link to="/">项目管理</Link><Icon name="right" /></span>
              <b className="clip" title={current.name}>{current.name}</b></> : <b>项目管理</b>}
          </div>
          <div className="row gap6">{picker}
            <button className="icon" aria-label="切换明暗主题" onClick={() => setDark(!dark)}><Icon name={dark ? 'sun' : 'moon'} /></button>
            <button className="icon hideSmall" aria-label="帮助" onClick={openHelp}><Icon name="help" /></button>
          </div>
        </header>
        {current && <nav className="spacenav" aria-label={current.name + ' 项目空间'}>
          {views.map(([path, label, icon]) => <NavLink key={path} end
            to={{pathname: '/projects/' + current.id + (path && '/' + path), search}}>
            <Icon name={icon} />{label}
          </NavLink>)}
        </nav>}
      </div>
      <main>{children}</main>
    </div>
    {help && <Modal title="使用指南" onClose={() => setHelp(false)}><div className="stack">
      <p>从左侧选择项目，或创建项目并填写公开 HTTPS 仓库地址。首次使用请先构建索引。</p>
      <p>在分析工作台输入问题，按 Ctrl / ⌘ + Enter 提交。可用相对文件路径或符号指定分析目标。</p>
      <p>在右上角切换快照。新问题和图谱查询会使用所选版本，历史回答仍对应原来的运行记录。</p>
      <p>图谱只返回匹配的局部关系。查询后可选择节点查看定义，或选择连线查看解析依据。</p>
      <Button onClick={() => setHelp(false)}>知道了</Button>
    </div></Modal>}
  </div>
}
