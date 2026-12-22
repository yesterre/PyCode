import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { createProject } from '../api/projects'
import { Button, Modal, ErrorState, Field, inputClass } from '../components/ui'

export function CreateProjectPage() {
  const [name, setName] = useState('')
  const [repo, setRepo] = useState('')
  const [branch, setBranch] = useState('')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const mutation = useMutation({mutationFn: () => createProject({name, repo_url: repo, branch: branch || null}),
    onSuccess: project => { void queryClient.invalidateQueries({queryKey: ['projects']}); navigate(`/projects/${project.id}`, {replace: true}) }})
  const submit = (event: FormEvent) => {event.preventDefault(); mutation.mutate()}
  const close = () => {if (!mutation.isPending) navigate('/', {replace: true})}
  return <Modal title="创建项目" onClose={close}>
    <form onSubmit={submit} className="stack">
      <div className="note">登记一个公开 HTTPS 仓库，随后在项目空间中构建索引。</div>
      <Field label="项目名称"><input className={inputClass} required value={name} onChange={e => setName(e.target.value)} placeholder="我的服务" /></Field>
      <Field label="仓库地址" hint="请输入服务器支持的公开 HTTPS 地址。"><input className={inputClass} required type="url" value={repo} onChange={e => setRepo(e.target.value)} placeholder="https://github.com/org/repo.git" /></Field>
      <Field label="分支（可选）"><input className={inputClass} value={branch} onChange={e => setBranch(e.target.value)} placeholder="使用仓库默认分支" /></Field>
      {mutation.error && <ErrorState error={mutation.error} />}
      <div className="between"><Button variant="secondary" onClick={close} disabled={mutation.isPending}>取消</Button><Button type="submit" disabled={mutation.isPending}>{mutation.isPending ? '正在创建…' : '创建项目'}</Button></div>
    </form>
  </Modal>
}
