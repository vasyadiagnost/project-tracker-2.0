import {useRef, useState, type FormEvent} from 'react'
import {ArrowDown, ArrowUp, Check, ChevronLeft, ChevronRight, ListChecks, Plus, Trash2, X} from 'lucide-react'
import {dateText, type State, type Preview} from './types'
import './editor.css'
import './wizard.css'

// New suggestions for 2.0. Original phase names and guidance come from the backend.
const suggestions = [
  ['Согласовать цель с заказчиком','Определить ожидаемый результат.\nЗаписать критерии приёмки.'],
  ['Сравнить варианты решения','Собрать исходные данные.\nОписать ограничения и риски каждого варианта.'],
  ['Согласовать план работ','Проверить оценки с исполнителями.\nУточнить зависимости и контрольные даты.'],
  ['Подготовить первую версию результата','Проверить готовность исходных материалов.\nСобрать замечания к первой версии.'],
  ['Проверить ход работ','Сравнить фактические сроки с планом.\nНазначить ответственных за устранение препятствий.'],
  ['Передать результат заказчику','Сверить результат с критериями приёмки.\nПолучить подтверждение приёмки.'],
  ['Подвести итоги с командой','Записать удачные решения.\nВыбрать улучшения для следующего проекта.'],
]
const steps = ['Проект','Фазы','Задачи','Сроки и связи','Итоги']
type Link = {pred:string, lag:number|null}
type Task = {
  key:string, stage:string, title:string, description:string, selected:boolean,
  anchor:string|null, duration:number|null, dri:string|null, incoming:Link[], notify:boolean
}
type Phase = {key:string, title:string, notes:string, selected:boolean}
const task = (key:string, stage:string, suggestion?:string[]):Task=>({
  key, stage, title:suggestion?.[0]??'', description:suggestion?.[1]??'', selected:!suggestion,
  anchor:null, duration:null, dri:null, incoming:[], notify:true
})
const number = (s:string)=>s===''?null:Number(s)

export function Wizard({state,preview,close}:{state:State,preview:Preview,close:()=>void}){
  const [opened] = useState(state)
  const [step,go] = useState(0)
  const [busy,working] = useState(false)
  const [project,setProject] = useState({title:'',goal:'',dri:'',start_date:'',target_date:''})
  const [phases,setPhases] = useState<Phase[]>(()=>opened.templates.map(({title,notes},i)=>({
    key:'phase-'+(i+1),title,notes,selected:true
  })))
  const [tasks,setTasks] = useState<Task[]>(()=>phases.map(({key},i)=>task('task-'+(i+1),key,suggestions[i])))
  const sequence = useRef(tasks.length)
  const [chosen,select] = useState('')
  const [configured,started] = useState(false)
  const [remember,store] = useState(false)
  const [templateName,name] = useState('')
  const [copyText,include] = useState(false)
  const [keep,setBaseline] = useState(true)
  const active = phases.filter(p=>p.selected)
  const selected = active.flatMap(p=>tasks.filter(t=>t.selected&&t.stage===p.key))
  const ready = selected.length>0&&selected.every(t=>t.anchor&&t.duration)
  const baseline = keep&&ready
  const contacts = opened.contacts.filter(c=>c.active!==false)
  const setPhase = (key:string,patch:Partial<Phase>)=>setPhases(items=>items.map(p=>p.key===key?{...p,...patch}:p))
  const setTask = (key:string,patch:Partial<Task>)=>setTasks(items=>items.map(t=>t.key===key?{...t,...patch}:t))
  function move(i:number,by:number){
    const next = [...phases]
    const [item] = next.splice(i,1)
    next.splice(i+by,0,item)
    setPhases(next)
  }
  function responsible(value:string|null,change:(key:string)=>void){
    return <label>Ответственный<select value={value||''} onChange={e=>change(e.target.value)}>
      <option value="">Не назначен</option>
      {contacts.map(c=><option key={c.id} value={c.id}>{c.name}
        {c.organization?' · '+c.organization:''}
        {contacts.some(x=>x.id!==c.id && x.name===c.name)?' · #'+c.id.slice(-6):''}
      </option>)}
    </select></label>
  }
  async function next(e:FormEvent){
    e.preventDefault()
    if(busy) return
    if(!step&&!configured){
      const preset=opened.custom_templates.find(t=>t.id===chosen)
      if(preset){
        setPhases(preset.stages.map(p=>({...p,selected:true})))
        setTasks(preset.tasks.map(row=>({notify:true,...row,selected:true,anchor:null,dri:null})))
        sequence.current=preset.tasks.length
      }
      started(true)
    }
    if(step<4){go(step+1); return}
    working(true)
    try {
      await preview({
        kind:'wizard', version:opened.version, baseline,
        ...(remember?{template:{name:templateName,include_text:copyText}}:{}),
        project:{...project,dri:project.dri||null,start_date:project.start_date||null,target_date:project.target_date||null},
        stages:active.map(({key,title,notes})=>({key,title,notes})),
        tasks:selected.map(({selected:_,...row})=>row)
      })
    } finally {working(false)}
  }

  return <form className="editor wizard" onSubmit={next} aria-label="Мастер планирования">
    <header>
      <span className="ed-icon"><ListChecks size={20} aria-hidden/></span>
      <h2>Мастер планирования</h2>
      <button type="button" onClick={close} aria-label="Закрыть мастер"><X size={20}/></button>
    </header>
    <ol aria-label="Шаги">
      {steps.map((label,i)=><li key={label} aria-current={step===i?'step':undefined} className={i<=step?'w-active':''}>
        <b>{i<step?<Check size={14} aria-hidden/>:i+1}</b><span>{label}</span>
      </li>)}
    </ol>
    <div key={step} className="ed-body">
      <h3 tabIndex={-1} ref={el=>{if(el && step && document.activeElement?.closest('footer')) el.focus()}}>
        {['Что нужно сделать?', 'Выберите фазы и их порядок','Подберите задачи для каждой фазы',
          'Задайте сроки и зависимости','Проверьте состав проекта'][step]}
      </h3>
      {step===0 && <div className="ed-fields">
        <label className="ed-wide">Название проекта<input required maxLength={255} autoFocus
          value={project.title} onChange={e=>setProject({...project,title:e.target.value})}/></label>
        {opened.custom_templates.length>0&&<label className="ed-wide">Набор фаз и задач
          <select value={chosen} disabled={configured} onChange={e=>select(e.target.value)}>
            <option value="">Стандартный · семь фаз</option>
            {opened.custom_templates.map(t=><option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>}
        <label className="ed-wide">Цель и результат<textarea rows={3} value={project.goal}
          onChange={e=>setProject({...project,goal:e.target.value})}/></label>
        {responsible(project.dri,dri=>setProject({...project,dri}))}
        <span/>
        <label>Дата начала<input type="date" value={project.start_date}
          onChange={e=>setProject({...project,start_date:e.target.value})}/></label>
        <label>Целевой дедлайн<input type="date" value={project.target_date}
          onChange={e=>setProject({...project,target_date:e.target.value})}/></label>
        <p className="ed-wide">Обязательное поле — название. Даты проекта не задают сроки задач автоматически.</p>
      </div>}
      {step===1 && <>
        <p>Можно менять названия и подсказки. Порядок фаз не создаёт зависимостей между работами.</p>
        {phases.map((p,i)=><fieldset key={p.key} className="w-phase" aria-label={p.title}>
          <div className="w-row">
            <label className="ed-check"><input type="checkbox" checked={p.selected}
              onChange={e=>setPhase(p.key,{selected:e.target.checked})}/>Включить фазу</label>
            <span>{i+1} / {phases.length}</span>
            <button type="button" disabled={i===0} onClick={()=>move(i,-1)} title="Выше" aria-label="Выше"><ArrowUp size={16}/></button>
            <button type="button" disabled={i===phases.length-1} onClick={()=>move(i,1)} title="Ниже" aria-label="Ниже"><ArrowDown size={16}/></button>
          </div>
          <label>Название фазы<input required disabled={!p.selected} maxLength={255} value={p.title}
            onChange={e=>setPhase(p.key,{title:e.target.value})}/></label>
          {p.selected && <label>Методические подсказки<textarea rows={2} value={p.notes}
            onChange={e=>setPhase(p.key,{notes:e.target.value})}/></label>}
        </fieldset>)}
      </>}
      {step===2 && <>
        <p>Это редактируемые предложения. Выберите нужные задачи или добавьте свои. Чек-лист попадёт в описание.</p>
        {active.length>0 && <button type="button" className="ed-add"
          onClick={()=>setTasks(tasks.map(t=>active.some(p=>p.key===t.stage)?{...t,selected:true}:t))}>
          <Check size={16}/> Выбрать все задачи
        </button>}
        {!active.length && <p>Фазы не выбраны. Вернитесь на предыдущий шаг или продолжите без задач.</p>}
        {active.map(p=><fieldset className="w-group" key={p.key}>
          <legend>{p.title}</legend>
          {tasks.filter(t=>t.stage===p.key).map(t=><div key={t.key} className="w-task">
            <label className="ed-check"><input type="checkbox" checked={t.selected}
              onChange={e=>setTask(t.key,{selected:e.target.checked})}/>Включить задачу</label>
            <label>Название задачи<input required disabled={!t.selected} maxLength={255} value={t.title}
              onChange={e=>setTask(t.key,{title:e.target.value})}/></label>
            {t.selected && <label>Чек-лист<textarea rows={2} value={t.description}
              onChange={e=>setTask(t.key,{description:e.target.value})}/></label>}
          </div>)}
          <button type="button" className="ed-add" onClick={()=>{
            const added = task('task-'+(++sequence.current),p.key)
            setTasks(items=>[...items,added])
          }}><Plus size={16}/> Добавить задачу</button>
        </fieldset>)}
      </>}
      {step===3 && <>
        <p>{selected.length?'Рабочая неделя с понедельника по пятницу. Связи «финиш → старт» добавляются вручную.':
          'Вы не выбрали задачи. Их можно добавить после создания проекта.'}</p>
        {!!selected.length&&<p>Для уведомлений также нужны разрешения в карточках проекта и контакта.</p>}
        {selected.map(t=><fieldset key={t.key} className="w-schedule" aria-label={t.title}>
          <small>{active.find(p=>p.key===t.stage)?.title}</small>
          <h4>{t.title}</h4>
          <div className="w-schedule-fields">
            <label>Начало<input type="date" value={t.anchor||''}
              onChange={e=>setTask(t.key,{anchor:e.target.value||null})}/></label>
            <label>Длительность, раб. дн.<input type="number" min={1} max={36500}
              value={t.duration??''} onChange={e=>setTask(t.key,{duration:number(e.target.value)})}/></label>
            {responsible(t.dri,dri=>setTask(t.key,{dri:dri||null}))}
          </div>
          <label className="ed-check"><input type="checkbox" checked={t.notify}
            onChange={e=>setTask(t.key,{notify:e.target.checked})}/>Разрешить уведомления участникам</label>
          {t.incoming.map((edge,i)=>{
            const edit = (values:Partial<Link>)=>setTask(t.key,{incoming:t.incoming.map((e,j)=>i===j?{...e,...values}:e)})
            const missing = edge.pred && !selected.some(other=>other.key===edge.pred)
            return <div key={i} className="ed-inline">
              <label>Предшественник<select required value={missing?'':edge.pred} onChange={e=>edit({pred:e.target.value})}>
                <option value="">{missing?'Задача исключена, выберите другую':'Выберите задачу'}</option>
                {selected.filter(other=>other.key!==t.key && (edge.pred===other.key||!t.incoming.some(link=>link.pred===other.key)))
                  .map(other=><option key={other.key} value={other.key}>{other.title}
                    {selected.some(x=>x.key!==other.key && x.title===other.title)?' · '+(selected.indexOf(other)+1):''}
                  </option>)}
              </select></label>
              <label>Лаг<input type="number" required min={0} value={edge.lag??''}
                onChange={e=>edit({lag:number(e.target.value)})}/></label>
              <button type="button" className="ed-remove" aria-label="Удалить связь"
                onClick={()=>setTask(t.key,{incoming:t.incoming.filter((_,j)=>i!==j)})}><Trash2 size={16}/></button>
            </div>
          })}
          <button type="button" className="ed-add" disabled={t.incoming.length>=selected.length-1}
            onClick={()=>setTask(t.key,{incoming:[...t.incoming,{pred:'',lag:0}]})}><Plus size={16}/> Добавить связь</button>
        </fieldset>)}
      </>}
      {step===4 && <>
        <div className="w-overview">
          <h4>{project.title}</h4><p>{project.goal}</p>
          <p>Ответственный · {contacts.find(c=>c.id===project.dri)?.name||'не назначен'}</p>
          <p>Начало · {dateText(project.start_date,true)}　Дедлайн · {dateText(project.target_date,true)}</p>
        </div>
        <div className="w-list">
          {active.map(p=><div key={p.key}><span>{p.title}</span><b>{selected.filter(t=>t.stage===p.key).length}</b></div>)}
          <div><strong>Всего задач</strong><strong>{selected.length}</strong></div>
        </div>
        <label className="ed-check"><input type="checkbox" disabled={!ready} checked={baseline}
          onChange={e=>setBaseline(e.target.checked)}/>Зафиксировать первоначальный план</label>
        <p>Для фиксации плана нужны рассчитанные сроки работ. Оставьте флажок снятым, чтобы создать черновик.</p>
        <label className="ed-check"><input type="checkbox" checked={remember} onChange={e=>store(e.target.checked)}/>Сохранить как шаблон</label>
        {remember&&<>
          <label>Имя шаблона<input required maxLength={120} value={templateName} onChange={e=>name(e.target.value)}/></label>
          <p>Сохранятся названия, порядок фаз, длительности и связи. Проверьте, что в названиях нет личных данных. Назначения и даты останутся в проекте.</p>
          <label className="ed-check"><input type="checkbox" checked={copyText} onChange={e=>include(e.target.checked)}/>Добавить подсказки и чек-листы</label>
        </>}
      </>}
      {state.version!==opened.version && <p className="ed-warning" role="status">Данные изменились во время планирования.</p>}
    </div>
    <footer>
      <button type="button" className="btn w-cancel" onClick={close}>Отмена</button>
      {step>0 && <button type="button" className="btn" onClick={()=>go(step-1)}><ChevronLeft/>Назад</button>}
      <button type="submit" className="primary" disabled={busy}>
        {busy?'Проверка…':step===4?'Предпросмотр':'Далее'}<ChevronRight aria-hidden/>
      </button>
    </footer>
  </form>
}
