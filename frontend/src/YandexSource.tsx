import {useEffect, useId, useRef, useState} from 'react'
import {CalendarClock, ChevronDown, RefreshCw, Settings} from 'lucide-react'
import {call, dateText, type Preview} from './types'
import {syncStatus, type SyncState} from './YandexCalendar'

export type Meeting = {
  kind:'meeting', date:string, title:string, time?:string, until?:string, all_day:boolean
}
type Change = {
  id:string, title:string, local:string, remote:string|null, remote_title:string|null,
  token:string, action:'create'|'pull'|'update'|'conflict'|'blocked'
}
type Snapshot = SyncState & {
  month:string, connected:boolean, updated:string|null,
  calendar?:string, skipped?:number,
  meetings:Meeting[], changes:Change[]
}
type Operation = 'status'|'sync'|'push'|'poll'
type Props = {
  month:string, zone:string, version:number, preview:Preview, configure:()=>void,
  show:(payload:{month:string,entries:Meeting[]})=>void
}
const labels = {
  update:'Изменена в трекере', conflict:'Расхождение', blocked:'Событие защищено',
  create:'Новая в Яндексе', pull:'Перенос в Яндексе'
}

export function YandexSource({month,zone,version,preview,show,configure}:Props){
  const title = 'Яндекс Календарь'
  const [data,setData] = useState<Snapshot|null>(null)
  const [busy,setBusy] = useState<Operation|null>(null)
  const [message,setMessage] = useState('')
  const [error,setError] = useState('')
  const [expanded,setExpanded] = useState(false)
  const [pending,setPending] = useState<Change|null>(null)
  const request = useRef(0)
  const details = useId()
  const current = data?.month===month?data:null
  const connected = data?.connected
  const auto = !!(connected && data?.auto)
  const wake = useRef<{before?:string|null, checks:number}|null>(null)

  async function run(op:Operation,change?:Change){
    const id = ++request.current
    const active = ()=>id===request.current
    const read = (action:'status'|'sync')=>call<Snapshot>({op:'yandex',action,month})
    setBusy(op)
    if(op!=='poll'){
      setError('')
      setMessage('')
      setPending(null)
    }
    try {
      if(op==='push' && change){
        await call({op:'yandex_push',month,id:change.id,token:change.token})
        if(!active())return
        setMessage('Событие сохранено в Яндексе.')
      }
      const manualWake = auto && op==='sync'
      const state = manualWake
        ?await call<Snapshot>({op:'yandex',action:'wake',month})
        :await read('status')
      if(!active())return
      if(state.connected && state.auto){
        // A status response carries no event rows. Keep this month's viewport during a background read.
        setData(old=>old?.auto && old.month===month
          ?{...state,meetings:old.meetings,changes:old.changes,skipped:old.skipped,updated:old.updated}
          :state)
        if(manualWake){
          wake.current={before:data?.lastSync,checks:4}
          setMessage('Запрошена синхронизация с Яндексом.')
        }
        if(wake.current){
          if(!state.running && (state.lastSync!==wake.current.before||state.syncError))wake.current=null
          else if(wake.current.checks>0){
            wake.current.checks--
            return
          }else wake.current=null
        }
        // While a background cycle runs, polling its status is enough. Read the
        // month's meetings once the cycle finishes rather than competing for DAV.
        if(op==='poll' && state.running && current?.updated)return
      }else{
        wake.current=null
        setData(state)
        show({month,entries:[]})
      }
      if(state.connected){
        if(op!=='poll')setBusy('sync')
        const updated = await read('sync')
        if(!active())return
        setData(updated)
        setError('')
        if(op==='poll'||manualWake)setMessage('')
        setPending(previous=>previous && updated.changes.some(row=>row.id===previous.id&&row.token===previous.token)
          ?previous:null)
        show({month,entries:updated.meetings})
      }
    } catch (reason) {
      if(active()){
        wake.current=null
        if(op==='poll'||op==='sync')setMessage('')
        setError(reason instanceof Error?reason.message:'Обновление не удалось.')
        if(op==='push')setData(old=>old?{...old,changes:[]}:old)
      }
    } finally {
      if(active())setBusy(null)
    }
  }
  useEffect(()=>{
    // Drop outdated responses, including an old account's data after disconnect.
    wake.current=null
    setPending(null)
    setBusy('status')
    if(!auto || !current)show({month,entries:[]})
    const timer = window.setTimeout(()=>{void run('status')},200)
    return ()=>{window.clearTimeout(timer);request.current++}
  },[month,zone,version])
  useEffect(()=>{
    if(!auto||busy)return
    const timer = window.setInterval(()=>void run('poll'),wake.current||data?.running?2500:60000)
    return ()=>window.clearInterval(timer)
  },[auto,busy,month,zone,version,data])

  const changes = (current?.changes??[]).filter(row=>!auto||row.action==='conflict'||row.action==='blocked')
  const updated = current?.updated && new Date(current.updated).toLocaleTimeString('ru')
  const disabled = busy!==null && busy!=='poll'
  const status = busy==='sync'?'Загрузка календаря…':busy==='push'?'Отправка события…':
    auto&&data?'Автосинхронизация · '+syncStatus(data):
    connected?(updated?'Обновлено в '+updated:'Вход сохранён'):
    'Встречи и сроки'
  function toggleDetails(){
    setExpanded(!expanded)
    setPending(null)
  }
  return <section className="cal-source cal-yandex" aria-label={title} data-provider="yandex"
    data-connected={!!connected} data-idle={!connected&&!error}>
    <div className="cal-source-banner">
      <div className="cal-source-intro">
        <CalendarClock size={22} aria-hidden/>
        <div>
          <h2>{title}</h2>
          {connected && data?.calendar && <small className="cal-provider-name" title={data.calendar}>{data.calendar}</small>}
          <span role="status">{status}</span>
        </div>
      </div>
      <div className="cal-source-row">
        {connected ? <>
          <button className="btn" disabled={disabled} onClick={()=>run('sync')}>
            <RefreshCw size={14} aria-hidden/>Обновить встречи Яндекса
          </button>
          {(!auto||changes.length>0||expanded) && <button type="button" className={'cal-source-toggle cal-yandex-toggle '+(expanded?'btn':'primary')}
            aria-expanded={expanded} aria-controls={details} onClick={toggleDetails}>
            {expanded?'Свернуть сверку':auto?'Разобрать конфликты':'Сверить сроки Яндекса'}
            {!expanded&&changes.length>0&&<b aria-hidden>{changes.length}</b>}
            <ChevronDown size={15} aria-hidden/>
          </button>}
        </>:<button className="primary" onClick={configure}>
          <Settings aria-hidden/>Настроить {title}
        </button>}
      </div>
    </div>
    {connected && !auto && <div className="cal-source-row">
      <span>Ручной режим</span>
      <button className="link" onClick={configure}><Settings aria-hidden/>Настроить автосинхронизацию</button>
    </div>}
    {auto && data?.syncError && <div className="cal-source-row">
      <p role="alert">{data.syncError}</p>
      <button className="link" onClick={configure}>Настройки Яндекса</button>
    </div>}
    {auto && !!data?.conflicts && <p role="status">Конфликтов во всех месяцах — {data.conflicts}.
      {!changes.length && !busy && ' Проверьте другой месяц.'}</p>}
    {message && <p role="status">{message}</p>}
    {!!current?.skipped && <p role="status">Пропущено событий Яндекса — {current.skipped}.</p>}
    {error && <div className="cal-source-row">
      <p role="alert">{error}</p>
      {connected && <button className="btn" onClick={configure}>Настроить {title}</button>}
    </div>}
    <div id={details} hidden={!expanded}>
      {connected && expanded && <div className="cal-source-body cal-yandex-body">
        <h3>{auto?'Конфликты за выбранный месяц':'Сверка сроков за выбранный месяц'} · {title}</h3>
        {auto?<p>Сравните значения и выберите, какой срок оставить. Принять можно только дату из Яндекса.
          При отправке в Яндекс изменятся название и дата события.</p>:
          <p>Переместите событие на весь день в Яндексе и обновите календарь, чтобы принять новый срок.
            Для отправки выберите задачу и проверьте название и дату. Остальные встречи не изменяются.</p>}
        {!busy && !error && !changes.length && current?.updated && <p>Расхождений в сроках и названиях нет.</p>}
        <div className="cal-source-diff">
          {changes.map(row=><div key={row.id}>
            <div className="cal-source-row">
              <div className="cal-source-info">
                <small>{labels[row.action]}</small>
                <b>{row.title}</b>
                <span>Трекер · {dateText(row.local,true)}</span>
                {row.remote && <span>Яндекс · {dateText(row.remote,true)}
                  {row.title!==row.remote_title && ' · '+(row.remote_title||'Без названия')}</span>}
              </div>
              {row.action==='blocked'?<span>Проверьте связь, приватность, участников и формат события в Яндексе.</span>:<>
                {row.remote && row.local!==row.remote &&
                  <button className="btn" disabled={disabled} onClick={()=>preview({kind:'yandex_due',
                    id:row.id,month,version,token:row.token})}>Принять срок из Яндекса…</button>}
                <button className="btn" disabled={disabled} onClick={()=>setPending(row)}>Передать в Яндекс…</button>
              </>}
            </div>
            {pending?.id===row.id && pending.token===row.token && <div className="cal-source-confirm">
              <p>{row.remote?'Заменить название и срок события':'Создать событие на весь день'}{' '}
                в календаре Яндекса «{data?.calendar}»?
                {' '}<b>{row.title} · {dateText(row.local,true)}</b></p>
              <p>Будут переданы это название, дата и служебные отметки для связи с задачей.</p>
              <div className="cal-source-row">
                <button className="btn" onClick={()=>setPending(null)}>Отмена</button>
                <button className="primary" disabled={disabled} onClick={()=>run('push',row)}>
                  Подтвердить отправку в Яндекс
                </button>
              </div>
            </div>}
          </div>)}
        </div>
      </div>}
    </div>
  </section>
}
