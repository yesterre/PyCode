import {useEffect, useId, useRef, type ButtonHTMLAttributes, type ReactNode} from 'react'
import {messageOf} from '../api/client'
import {statusLabel} from '../presentation'
import {Icon} from './Icon'

export function Card({children, className = ''}: {children: ReactNode; className?: string}) {
  return <section className={'panel ' + className}>{children}</section>
}
export function Button({children, className = '', variant = 'primary', ...props}:
  ButtonHTMLAttributes<HTMLButtonElement> & {variant?: 'primary'|'secondary'|'quiet'}) {
  const style = {primary: 'primary', secondary: 'btn', quiet: 'ghost'}[variant]
  return <button type="button" {...props} className={style + ' ' + className}>{children}</button>
}
export function Badge({children, tone = 'neutral'}: {children: ReactNode; tone?: 'neutral'|'good'|'bad'|'working'}) {
  return <span className={'pill ' + (tone === 'working' ? 'amber' : tone)}>{children}</span>
}
export function StatusBadge({status}: {status: string}) {
  const tone = ['ready','completed','live'].includes(status) ? 'good' :
    ['failed','gap','unavailable'].includes(status) ? 'bad' :
      ['running','queued','indexing','preparing','reconnecting'].includes(status) ? 'working' : 'neutral'
  return <Badge tone={tone}><i className="dot" />{status === 'ready' ? '索引就绪' : statusLabel(status)}</Badge>
}
export function Spinner({label = '加载中…'}: {label?: string}) {
  return <div role="status" className="row muted"><span className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent" />{label}</div>
}
export function EmptyState({title, detail}: {title: string; detail?: string}) {
  return <div className="empty"><Icon name="folder" /><p>{title}</p>{detail && <p className="small">{detail}</p>}</div>
}
export function ErrorState({error}: {error: unknown}) {
  return <div role="alert" className="note bad">{messageOf(error)}</div>
}
export function Field({label, children, hint}: {label: string; children: ReactNode; hint?: string}) {
  return <div><label>{label}{children}</label>{hint && <p className="mt-1 small muted">{hint}</p>}</div>
}
export const inputClass = 'text-sm'
export function SectionHeading({title, subtitle, action}: {title: string; subtitle?: string; action?: ReactNode}) {
  return <div className="mb-4 between wrap"><div><h2>{title}</h2>{subtitle && <p className="sub mt-1">{subtitle}</p>}</div>{action}</div>
}
export function PageHeading({title, subtitle, children}: {title: string; subtitle: string; children?: ReactNode}) {
  return <div className="heading pageheading"><div><h1>{title}</h1><p>{subtitle}</p></div>{children}</div>
}
export function Modal({title, children, onClose, wide}: {title: string; children: ReactNode; onClose: () => void; wide?: boolean}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current!
    if (dialog.showModal) dialog.showModal()
    else dialog.open = true
    return () => dialog.close?.()
  }, [])
  return <dialog ref={ref} className={wide ? 'wide' : ''} aria-labelledby={id}
    onCancel={event => {event.preventDefault(); onClose()}}
    onClick={event => {if (event.target === event.currentTarget) onClose()}}>
    <div className="between modalhead"><h2 id={id}>{title}</h2>
      <button className="icon" aria-label="关闭" onClick={onClose}><Icon name="close" /></button>
    </div>
    <div className="modalbody">{children}</div>
  </dialog>
}
