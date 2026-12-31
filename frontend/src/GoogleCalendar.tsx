import {useEffect, useId, useRef, useState} from 'react'
import {CalendarClock, ChevronDown, FileJson, RefreshCw, Settings} from 'lucide-react'
import {call, dateText, type Preview, type State} from './types'
import {syncStatus, type SyncState} from './YandexCalendar'

export type Meeting = {
  kind:'meeting', date:string, title:string, time?:string, until?:string, all_day:boolean
}
type Change = {
  id:string, title:string, local:string, remote:string|null, remote_title:string|null,
  token:string, action:'create'|'pull'|'update'|'conflict'|'blocked'
}
type Snapshot = SyncState & {
  month:string, supported:boolean, configured?:boolean, connected:boolean, updated:string|null,
  calendar?:string, skipped?:number,
  meetings:Meeting[], changes:Change[]
}
type Operation = 'status'|'sync'|'push'|'poll'
type AccountAction = 'status'|'connect'|'disconnect'|'install'
type Props = {
  service:'google'|'yandex', month:string, zone:string, version:number, preview:Preview, configure:()=>void,
  show:(payload:{month:string,entries:Meeting[]})=>void
}
const labels = {
  update:'Изменена в трекере', conflict:'Расхождение', blocked:'Событие защищено'
}

export function GoogleSettings({state}:{state:State}){
  const [data,setData] = useState<Snapshot|null>(null)
  const [busy,setBusy] = useState<AccountAction|null>('status')
  const [error,setError] = useState('')
  const request = useRef(0)
  const ready = data?.configured
  const connected = data?.connected
  const disabled = busy!==null
  const month = state.today.slice(0,7)
  async function account(action:AccountAction){
    const id = ++request.current
    setBusy(action)
    setError('')
    try {
      if(action==='install'){
        const result = await call<{configured:boolean}>({op:'google_client'})
        if(id!==request.current || !result.configured)return
      }
      const response = await call<Snapshot>({op:'google',action:action==='install'?'status':action,month})
      if(id===request.current)setData(response)
    } catch (reason) {
      if(id===request.current)setError(reason instanceof Error?reason.message:'Проверьте настройки Google.')
    } finally {
      if(id===request.current)setBusy(null)
    }
  }
  useEffect(()=>{
    // Visiting Settings checks local configuration only. OAuth needs an explicit click.
    void account('status')
    return ()=>{request.current++}
  },[])
  const status = busy==='connect'?'Завершите вход в системном браузере в течение пяти минут.':
    busy==='install'?'Выбор файла…':busy==='disconnect'?'Отключение…':busy==='status'?'Проверка настроек…':
    connected?'Вход сохранён':ready?'Приложение настроено. Выберите аккаунт Google.':
    'Встречи рядом с задачами и перенос сроков в обе стороны.'
  return <section id="google-settings" className="cal-google panel" tabIndex={-1} aria-label="Google Календарь">
    <div className="cal-google-intro">
      <CalendarClock size={23} aria-hidden/>
      <div>
        <h2>Google Календарь</h2>
        <span role="status">{status}</span>
      </div>
    </div>
    {error && <div className="cal-google-row">
      <p role="alert">{error}</p>
      <button className="btn" disabled={disabled} onClick={()=>account('status')}>Проверить настройки</button>
    </div>}
    {data?.supported===false?<p>Для безопасного хранения доступа требуется Windows.</p>:connected?<div>
      {!ready && <p role="alert">Настройки Google недоступны. Отключите календарь и выберите JSON заново.</p>}
      <p>Откройте «Календарь» для просмотра встреч в часовом поясе {state.settings.zone||'компьютера'}.
        Нажмите «Сверить сроки», чтобы отправить задачу или принять перенос из Google.</p>
      <p>Отключение удаляет локальный ключ доступа. События остаются в Google.
        Полностью отозвать разрешение можно в настройках аккаунта Google.</p>
      <button className="btn" disabled={disabled} onClick={()=>account('disconnect')}>Отключить на этом устройстве</button>
    </div>:data && <div className="cal-google-login">
      {!ready && <>
        <h3>Однократная настройка приложения</h3>
        <p>Для входа Project Tracker нужно один раз зарегистрировать в Google Cloud.
          Выберите JSON настольного OAuth-клиента. Настройки сохранятся в этом профиле Windows.</p>
        <details>
          <summary>Где взять файл Google?</summary>
          <p>Запросите файл у администратора приложения или зарегистрируйте приложение в своём проекте
            Google Cloud. Включите Google Calendar API, настройте экран согласия, создайте OAuth-клиент
            типа «Настольное приложение» и скачайте JSON.</p>
        </details>
      </>}
      {ready && <p>В системном браузере выберите аккаунт и подтвердите доступ к календарю.
        Если Google попросит пароль или код подтверждения, вводите их только на странице Google.</p>}
      <div className="cal-google-row">
        {!ready && <button className="primary" disabled={disabled} onClick={()=>account('install')}>
          <FileJson aria-hidden/>Выбрать файл Google
        </button>}
        <button className={ready?'primary':'btn'} disabled={disabled||!ready} onClick={()=>account('connect')}>
          Войти через Google
        </button>
      </div>
      <p>Google запросит чтение и изменение событий во всех календарях, которыми вы владеете.
        Project Tracker загружает встречи основного календаря при открытии, смене месяца и изменении задач.
        Для отправки названия, срока и отметок связи нужно отдельное подтверждение.</p>
    </div>}
  </section>
}

// Each mounted service owns its own requests, credentials status and pending confirmation.
export function CalendarSource({service,month,zone,version,preview,show,configure}:Props){
  const yandex = service==='yandex'
  const name = yandex?'Яндекс':'Google'
  const title = name+' Календарь'
  const from = yandex?'Яндекса':'Google'
  const labelsForService = {...labels,create:yandex?'Новая в Яндексе':'Новая в Google',
    pull:yandex?'Перенос в Яндексе':'Перенос в Google'}
  const [data,setData] = useState<Snapshot|null>(null)
  const [busy,setBusy] = useState<Operation|null>(null)
  const [message,setMessage] = useState('')
  const [error,setError] = useState('')
  const [expanded,setExpanded] = useState(false)
  const [pending,setPending] = useState<Change|null>(null)
  const request = useRef(0)
  const details = useId()
  const current = data?.month===month?data:null
  const connected = data?.connected && (yandex||data.configured)
  const auto = !!(yandex && connected && data?.auto)
  const wake = useRef<{before?:string|null, checks:number}|null>(null)

  async function run(op:Operation,change?:Change){
    const id = ++request.current
    const active = ()=>id===request.current
    const read = (action:'status'|'sync')=>call<Snapshot>({op:service,action,month})
    setBusy(op)
    if(op!=='poll'){
      setError('')
      setMessage('')
      setPending(null)
    }
    try {
      if(op==='push' && change){
        await call({op:yandex?'yandex_push':'google_push',month,id:change.id,token:change.token})
        if(!active())return
        setMessage(yandex?'Событие сохранено в Яндексе.':'Событие сохранено в Google.')
      }
      const manualWake = auto && op==='sync'
      const state = manualWake
        ?await call<Snapshot>({op:'yandex',action:'wake',month})
        :await read('status')
      if(!active())return
      if(yandex && state.connected && state.auto){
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
      if(state.connected && (yandex||state.configured)){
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
  },[service,month,zone,version])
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
    data?.connected?'Проверьте настройки подключения.':
    data?.configured?'Файл клиента добавлен. Осталось войти в Google.':
    'Встречи и сроки'
  function toggleDetails(){
    setExpanded(!expanded)
    setPending(null)
  }
  return <section className={'cal-source cal-'+service} aria-label={title} data-provider={service}
    data-connected={!!connected} data-idle={!connected&&!data?.configured&&!error}>
    <div className="cal-google-banner">
      <div className="cal-google-intro">
        <CalendarClock size={22} aria-hidden/>
        <div>
          <h2>{title}</h2>
          {yandex && connected && data?.calendar && <small className="cal-provider-name" title={data.calendar}>{data.calendar}</small>}
          <span role="status">{status}</span>
        </div>
      </div>
      <div className="cal-google-row">
        {connected ? <>
          <button className="btn" disabled={disabled} onClick={()=>run('sync')}>
            <RefreshCw size={14} aria-hidden/>{yandex?'Обновить встречи Яндекса':'Обновить встречи'}
          </button>
          {(!auto||changes.length>0||expanded) && <button type="button" className={'cal-source-toggle cal-'+service+'-toggle '+(expanded?'btn':'primary')}
            aria-expanded={expanded} aria-controls={details} onClick={toggleDetails}>
            {expanded?'Свернуть сверку':auto?'Разобрать конфликты':yandex?'Сверить сроки Яндекса':'Сверить сроки'}
            {!expanded&&changes.length>0&&<b aria-hidden>{changes.length}</b>}
            <ChevronDown size={15} aria-hidden/>
          </button>}
        </>:<button className="primary" onClick={configure}>
          <Settings aria-hidden/>Настроить {title}
        </button>}
      </div>
    </div>
    {yandex && connected && !auto && <div className="cal-google-row">
      <span>Ручной режим</span>
      <button className="link" onClick={configure}><Settings aria-hidden/>Настроить автосинхронизацию</button>
    </div>}
    {auto && data?.syncError && <div className="cal-google-row">
      <p role="alert">{data.syncError}</p>
      <button className="link" onClick={configure}>Настройки Яндекса</button>
    </div>}
    {auto && !!data?.conflicts && <p role="status">Конфликтов во всех месяцах — {data.conflicts}.
      {!changes.length && !busy && ' Проверьте другой месяц.'}</p>}
    {message && <p role="status">{message}</p>}
    {!!current?.skipped && <p role="status">Пропущено событий Яндекса — {current.skipped}.</p>}
    {error && <div className="cal-google-row">
      <p role="alert">{error}</p>
      {connected && <button className="btn" onClick={configure}>Настроить {title}</button>}
    </div>}
    <div id={details} hidden={!expanded}>
      {connected && expanded && <div className={'cal-source-body cal-'+service+'-body'}>
        <h3>{auto?'Конфликты за выбранный месяц':'Сверка сроков за выбранный месяц'} · {title}</h3>
        {auto?<p>Сравните значения и выберите, какой срок оставить. Принять можно только дату из Яндекса.
          При отправке в Яндекс изменятся название и дата события.</p>:
          <p>Переместите событие на весь день в {yandex?'Яндексе':'Google'} и обновите календарь, чтобы принять новый срок.
            Для отправки выберите задачу и проверьте название и дату. Остальные встречи не изменяются.</p>}
        {!busy && !error && !changes.length && current?.updated && <p>Расхождений в сроках и названиях нет.</p>}
        <div className="cal-google-diff">
          {changes.map(row=><div key={row.id}>
            <div className="cal-google-row">
              <div className="cal-google-info">
                <small>{labelsForService[row.action]}</small>
                <b>{row.title}</b>
                <span>Трекер · {dateText(row.local,true)}</span>
                {row.remote && <span>{name} · {dateText(row.remote,true)}
                  {row.title!==row.remote_title && ' · '+(row.remote_title||'Без названия')}</span>}
              </div>
              {row.action==='blocked'?<span>Проверьте связь, приватность, участников и формат события в {yandex?'Яндексе':'Google'}.</span>:<>
                {row.remote && row.local!==row.remote &&
                  <button className="btn" disabled={disabled} onClick={()=>preview({kind:yandex?'yandex_due':'google_due',
                    id:row.id,month,version,token:row.token})}>Принять срок из {from}…</button>}
                <button className="btn" disabled={disabled} onClick={()=>setPending(row)}>Передать в {name}…</button>
              </>}
            </div>
            {pending?.id===row.id && pending.token===row.token && <div className="cal-google-confirm">
              <p>{row.remote?'Заменить название и срок события':yandex?'Создать событие на весь день':'Создать личное событие на весь день'}
                {yandex?' в календаре Яндекса «'+data?.calendar+'»?':' в основном календаре Google?'}
                {' '}<b>{row.title} · {dateText(row.local,true)}</b></p>
              <p>Будут переданы это название, дата и служебные отметки для связи с задачей.</p>
              <div className="cal-google-row">
                <button className="btn" onClick={()=>setPending(null)}>Отмена</button>
                <button className="primary" disabled={disabled} onClick={()=>run('push',row)}>
                  {yandex?'Подтвердить отправку в Яндекс':'Подтвердить отправку'}
                </button>
              </div>
            </div>}
          </div>)}
        </div>
      </div>}
    </div>
  </section>
}
