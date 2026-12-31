// All routing, authorisation, clocks and message formatting are owned by Python.
// The UI displays the returned parts verbatim, including their original boundaries.
export type StartupConfig = {
  owner:boolean, personal:boolean, reminders:boolean, today:boolean, overdue:boolean, soon:boolean,
  days:number[], recipients:string[]
}
export type StartupSummary = {enabled:boolean, running:boolean, paused:boolean, reason:string}
export type Attempt = {
  id:string, time:string, recipient:string, part:number, total:number, status:string, reason:string, review:boolean
}
export type StartupStatus = {
  config:StartupConfig, work:boolean, saved:boolean, consent:boolean, reason:string, running:boolean,
  last:{time:string, processed:number, submitted:number, unknown:number, reasons:string[]}|null,
  history:Attempt[], revision:string
}
export type PreviewPart = {
  recipient:string, chat:string, text:string, overdue:string[], part:number, total:number
}
export type StartupPreview = {
  token:string, allowed:boolean, reason:string, skipped:string[], parts:PreviewPart[]
  deferred?:{recipient:string,chat:string,overdue:string[]}[]
}
export type Resolution = 'submitted'|'retry'
export type StartupRequest =
  | {op:'max_auto_status'|'max_auto_disable'|'max_auto_stop'}
  | {op:'max_auto_preview',config:StartupConfig}
  | {op:'max_auto_save',config:StartupConfig,token:string,confirmed:true}
  | {op:'max_auto_resolve',id:string,action:Resolution,confirmed:true}

export const weekdays = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']
export const categories = {
  owner:'Сводка руководителю',
  personal:'Личные сводки исполнителям',
  reminders:'Напоминания о сроках',
  today:'Срок сегодня',
  overdue:'Срок истёк',
  soon:'Близится срок'
}
export function selected<T extends string|number>(items:T[],value:T,enabled:boolean){
  return enabled ? [...new Set([...items,value])] : items.filter(item=>item!==value)
}
export function summary(config:StartupConfig){
  const digest = [config.owner&&categories.owner,config.personal&&categories.personal].filter(Boolean)
  const events = (['today','overdue','soon'] as const).filter(key=>config[key]).map(key=>categories[key])
  const days = weekdays.filter((_,index)=>config.days.includes(index))
  return [
    digest.length && digest.join(' · ')+' — '+(days.join(', ')||'дни не выбраны'),
    config.reminders && categories.reminders+' — '+(events.join(', ')||'события не выбраны')
  ].filter(Boolean).join('\n')
}
export function previewGroups(parts:PreviewPart[]){
  const groups = new Map<string,{recipient:string,chat:string,parts:PreviewPart[],overdue:string[]}>()
  for(const part of parts){
    // Chat IDs always stay strings. Two people may have the same display name.
    const key = JSON.stringify([part.recipient,part.chat])
    let group = groups.get(key)
    if(!group){
      group = {recipient:part.recipient,chat:part.chat,parts:[],overdue:[]}
      groups.set(key,group)
    }
    group.parts.push(part)
    group.overdue.push(...part.overdue)
  }
  return Array.from(groups.values())
}
export const attemptLabels:Record<string,string> = {
  submitted:'Команда отправки выполнена',unknown:'Требует проверки',refused:'Отказ до отправки',
  cancelled:'Отменено',verified:'Подтверждено при сверке',retry:'Повтор разрешён',reserved:'В обработке'
}
export function stamp(value:string, zone:string){
  const date = new Date(value)
  if(Number.isNaN(date.valueOf()))return value
  const format:Intl.DateTimeFormatOptions = {year:'numeric',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',second:'2-digit'}
  try{
    return date.toLocaleString('ru',{...format,timeZone:zone||undefined})
  }catch{
    // Some zones available in Python may be missing in older WebKit versions.
    return date.toISOString().replace('T',' ').slice(0,19)+' UTC'
  }
}
