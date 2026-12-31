import {useId, useState, type FormEvent} from 'react'
import {AlertTriangle, CalendarDays, Check, GitBranch, Plus, Trash2, X} from 'lucide-react'
import {dateText as date, type Row, type State, type Preview} from './types'
import {CalendarFields} from './Editor'
import './recovery.css'

type Common = {state:State, pid:string, preview:Preview}
type Controls = Common & {active:boolean, setActive:(next:boolean)=>void}
type Form = Common & {taskId:string, close:()=>void}
type Link = {pred:string, lag:number|null}

function delta(days:number|null|undefined) {
  return days == null ? '—' : new Intl.NumberFormat('ru', {signDisplay:'exceptZero'}).format(days) + ' дн.'
}

function Comparison({plan,project}:{plan:Row,project:Row}){
  const estimate = plan.recovery_forecast
  const finish = (row?:Row)=>row?.incomplete ? 'Неполный план' : date(row?.finish,true)
  return <dl className="rc-comparison" aria-label="Сравнение финиша проекта">
    <div><dt>Первоначальный</dt><dd>{plan.baseline ? finish(plan.original??plan.baseline) : 'Не зафиксирован'}</dd></div>
    <div><dt>Актуальный</dt><dd>{finish(plan.current)}</dd></div>
    <div><dt>Антикризисный</dt><dd>{finish(plan.recovery)}</dd></div>
    <div><dt>Дедлайн</dt><dd>{date(project.target_date,true)}</dd></div>
    <div className="rc-focus"><dt>Прогноз по черновику</dt>
      <dd>{!estimate || estimate.incomplete ? 'Не рассчитан' : date(estimate.finish,true)}</dd>
    </div>
    <div className="rc-delta">
      <dt>Отклонение прогноза по черновику, кал. дн.</dt>
      <dd>
        <span>От первоначального <b>{delta(estimate?.vs_original)}</b></span>
        {plan.original&&<span>От последней фиксации <b>{delta(estimate?.vs_baseline)}</b></span>}
        <span>От актуального <b>{delta(estimate?.vs_current)}</b></span>
        <span>От дедлайна <b>{delta(estimate?.delta)}</b></span>
      </dd>
    </div>
  </dl>
}

function RecoveryCalendar({calendar,save,close,busy}:{calendar:Row, save:(cal:Row)=>void, close:()=>void, busy:boolean}){
  const [value,set] = useState(calendar)
  return <form className="editor rc-calendar" onSubmit={event=>{event.preventDefault();save(value)}}>
    <fieldset disabled={busy}>
      <legend>Рабочий календарь черновика</legend>
      <CalendarFields value={value} change={set}/>
    </fieldset>
    <div className="actions">
      <button type="button" className="btn" onClick={close}>Отмена</button>
      <button type="submit" className="primary" disabled={busy}>Проверить календарь</button>
    </div>
  </form>
}

export function RecoveryControls(props:Controls){
  return <Panel key={props.pid+'-'+props.state.version} {...props}/>
}

function Panel({state,pid,preview,active,setActive}:Controls){
  const [calendar,setCalendar] = useState(false)
  const [busy,setBusy] = useState(false)
  const id = useId()
  const plan = state.plans[pid], project = state.projects.find(p=>p.id===pid)
  if(!project || !plan) return null
  const draft = plan.recovery
  const run = async (kind:string, options:Row={})=>{
    setBusy(true)
    try { await preview({kind,project_id:pid,...options}) }
    finally { setBusy(false) }
  }
  return <section className={'rc-panel'+(active && draft?' rc-active':'')} aria-label="Антикризисный план">
    <div className="rc-bar">
      <div className="rc-label">
        <GitBranch aria-hidden size={18}/>
        <div><strong>Антикризисный план</strong>
          <small>{draft ? 'Черновик сохранён отдельно' : 'Проверьте другой график без изменения задач'}</small>
        </div>
      </div>
      {!draft ? <div className="actions">
        <button className="btn" disabled={busy} onClick={()=>run('recovery')}>Из актуального плана</button>
        <button className="btn" disabled={busy||plan.forecast_stale} onClick={()=>run('recovery',{from_forecast:true})}>Из прогноза</button>
      </div> : <>
        <div role="group" aria-label="Редактируемый план" className="rc-switch">
          <button aria-pressed={!active} onClick={()=>{setCalendar(false);setActive(false)}}>Актуальный</button>
          <button aria-pressed={active} disabled={plan.stale} onClick={()=>setActive(true)}>Антикризисный</button>
        </div>
        <div className="actions">
          {active && !plan.stale && <button className="btn" aria-expanded={calendar} aria-controls={id}
            onClick={()=>setCalendar(!calendar)}><CalendarDays/>Календарь</button>}
          <button className="btn" disabled={busy} onClick={()=>run('discard')}><Trash2/>Удалить черновик</button>
          {active && !plan.stale && <button className="primary" disabled={busy || calendar}
            onClick={()=>run('approve')}><Check/>Принять план</button>}
        </div>
      </>}
    </div>
    {draft && plan.stale && <p role="alert" className="notice">
      <AlertTriangle size={17}/>Черновик устарел. Изменился актуальный план или остаток работы. Удалите черновик и создайте новый.
    </p>}
    {draft && active && !plan.stale && <>
      <Comparison plan={plan} project={project}/>
      <p className="rc-hint">Откройте строку для правки. Принятие создаст новую версию актуального плана и применит указанные оценки остатка. Даты факта сохранятся.</p>
      <div id={id} hidden={!calendar}>
        {calendar && <RecoveryCalendar calendar={draft.calendar} busy={busy} close={()=>setCalendar(false)}
          save={value=>run('recovery',{calendar:value})}/>}
      </div>
    </>}
  </section>
}

const numberOrNull = (value:string)=>value === '' ? null : Number(value)

export function RecoveryForm(props:Form){
  const {state,pid,taskId,close} = props
  const plan = state.plans[pid]
  const task = state.tasks.find(t=>t.id===taskId && t.project_id===pid)
  if(!task || plan?.stale || !plan?.recovery?.tasks[taskId]){
    return <div className="review"><p role="alert">Черновик недоступен или устарел.</p>
      <button className="btn" onClick={close}>Закрыть</button></div>
  }
  return <TaskEditor key={taskId} {...props} task={task} draft={plan.recovery}/>
}

function TaskEditor({state,pid,taskId,task,draft,preview,close}:Form & {task:Row,draft:Row}){
  const [version] = useState(state.version)
  const [resize,setResize] = useState(false)
  const [busy,setBusy] = useState(false)
  const [changes,setChanges] = useState<Row>({})
  const [links,setLinks] = useState<Link[]>(()=>draft.edges.filter((e:Row)=>e.succ===taskId)
    .map(({pred,lag}:Row)=>({pred,lag})))
  const [editedLinks,markLinks] = useState(false)
  const heading = useId()
  const row = draft.rows[taskId], original = draft.tasks[taskId], milestone = original.kind==='milestone'
  const remaining = Object.hasOwn(draft.remaining, taskId) ? draft.remaining[taskId] : task.remaining
  const values = {...original, remaining, finish:row.finish, ...changes}
  const candidates = state.tasks.filter(t=>t.project_id===pid && t.id!==taskId)
  const update = (patch:Row)=>setChanges(old=>({...old,...patch}))
  function connections(next:Link[]){
    setLinks(next)
    markLinks(true)
  }
  async function submit(event:FormEvent){
    event.preventDefault()
    if(busy || state.version!==version) return
    const edit:Row = {id:taskId,...changes}
    if(resize){delete edit.duration;edit.finish=values.finish}
    else delete edit.finish
    if(editedLinks) edit.incoming=links
    setBusy(true)
    try{ await preview({kind:'recovery',project_id:pid,edits:[edit]}) }
    finally{setBusy(false)}
  }
  return <form className="editor rc-form" aria-labelledby={heading} onSubmit={submit}>
    <header>
      <span className="ed-icon"><GitBranch aria-hidden size={19}/></span>
      <div><small>Антикризисный черновик</small><h2 id={heading}>{task.title}</h2></div>
      <button aria-label="Закрыть форму" type="button" onClick={close}><X size={20}/></button>
    </header>
    <div className="ed-body">
      <div className="ed-fields">
        <p className="ed-wide ed-plan">
          <span>Актуальный финиш <b>{date(task.finish,true)}</b></span>
          <span>Финиш в черновике <b>{date(row.finish,true)}</b></span>
          <span>Факт начала <b>{date(task.actual_start,true)}</b></span>
        </p>
        <label>{milestone?'Дата вехи':'Начало не раньше'}
          <input type="date" value={values.anchor||''} onChange={e=>update({anchor:e.target.value||null})}/>
        </label>
        {!milestone && <>
          {resize ? <label>Окончание
            <input type="date" required value={values.finish||''} onChange={e=>update({finish:e.target.value||null})}/>
          </label> : <label>Длительность, раб. дн.
            <input type="number" min={1} max={36500} value={values.duration??''}
              onChange={e=>update({duration:numberOrNull(e.target.value)})}/>
          </label>}
          <label className="ed-check">
            <input type="checkbox" checked={resize} onChange={e=>setResize(e.target.checked)}/>Указать дату окончания
          </label>
          {task.active && <label>Остаток, раб. дн.
            <input type="number" min={1} max={36500} placeholder="Не оценён" value={values.remaining??''}
              onChange={e=>update({remaining:numberOrNull(e.target.value)})}/>
            <small>Текущая оценка · {task.remaining??'не указана'}</small>
          </label>}
        </>}
      </div>
      <fieldset className="rc-links">
        <legend>Предшественники в черновике</legend>
        <p>Удалите связь для параллельной работы или добавьте ограничение по финишу предшественника.</p>
        {links.map((edge,index)=>{
          const change = (patch:Partial<Link>)=>connections(links.map((link,i)=>i===index?{...link,...patch}:link))
          return <div className="ed-inline" key={index}>
            <label>Предшественник {index+1}
              <select required value={edge.pred} onChange={e=>change({pred:e.target.value})}>
                <option value="">Выберите работу</option>
                {candidates.filter(t=>t.id===edge.pred || (!t.archived && !links.some(l=>l.pred===t.id)))
                  .map(t=><option key={t.id} value={t.id}>{t.title}</option>)}
              </select>
            </label>
            <label>Лаг, раб. дн.
              <input type="number" required min={0} value={edge.lag??''}
                onChange={e=>change({lag:numberOrNull(e.target.value)})}/>
            </label>
            <button type="button" className="ed-remove" aria-label={'Удалить связь '+(index+1)}
              onClick={()=>connections(links.filter((_,i)=>i!==index))}><Trash2 size={17}/></button>
          </div>
        })}
        <button className="ed-add" type="button" disabled={!candidates.some(t=>!t.archived&&!links.some(l=>l.pred===t.id))}
          onClick={()=>connections([...links,{pred:'',lag:0}])}><Plus size={16}/>Добавить связь</button>
        {original.needs_resolution&&!links.length && <label className="ed-check">
          <input type="checkbox" checked={editedLinks} onChange={e=>markLinks(e.target.checked)}/>
          Подтверждаю отсутствие зависимостей
        </label>}
      </fieldset>
      {version!==state.version && <p className="ed-warning" role="alert">Данные изменились. Откройте работу заново.</p>}
    </div>
    <footer><small>Изменения затронут только черновик.</small>
      <button type="button" className="btn" onClick={close}>Отмена</button>
      <button type="submit" className="primary" disabled={busy || version!==state.version}>Проверить изменения</button>
    </footer>
  </form>
}
