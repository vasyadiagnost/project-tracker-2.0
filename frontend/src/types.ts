import type {StartupRequest,StartupSummary} from './maxStartupModel'
export type Row = Record<string,any>
export type Action = Row
export type State = {
 max_auto?:StartupSummary,
 trash:Row[],
 today:string, version:number, settings:Row, projects:Row[], tasks:Row[], stages:Row[], contacts:Row[], notes:Row[],
 edges:{pred:string,succ:string,lag:number,project_id:string}[], plans:Record<string,Row>,
 calendar:{date:string,task_id:string,kind:'due'|'milestone'|'control'|'reminder',time?:string}[], workload:Record<string,Row>, statuses:string[],
 events:Row[], templates:Row[], custom_templates:{id:string,name:string,stages:{key:string,title:string,notes:string}[],tasks:{key:string,stage:string,title:string,duration:number|null,description:string,incoming:{pred:string,lag:number}[]}[]}[], diagnostics:Row, profile:string
}
export type Request = {op:'read'} | {op:'preview',action:Action} | {op:'confirm',action:Action,token:string}
 | {op:'google_client'|'report_folder'|'choose_report_folder'|'open_report_folder'}
 | {op:'google',action:'status'|'sync'|'connect'|'disconnect',month:string}
 | {op:'google_push',month:string,id:string,token:string}
 | {op:'yandex',action:'status'|'sync'|'disconnect'|'enable_auto'|'disable_auto'|'wake',month:string}
 | {op:'yandex_discover',login:string,password:string}
 | {op:'yandex_connect'|'yandex_connect_auto',id:string,month:string}
 | {op:'yandex_cancel'|'yandex_help'}
 | {op:'yandex_push',month:string,id:string,token:string}
 | {op:'max_inspect',id:string}
 | {op:'max_pause',paused:boolean}
 | StartupRequest
 | {op:'max_session',action:'login'|'status'|'close'|'save'|'forget'|'chat'} | {op:'max_review',id:string} | {op:'max_submit',id:string,token:string,chat:string}
 | {op:'seen',id:string,seen:boolean} | {op:'history',table:string,id:string} | {op:'baseline',project_id:string,id:number}
 | {op:'backups'} | {op:'backup'} | {op:'restore',name:string,sha256:string,version:number}
 | {op:'refresh'} | {op:'report',filters:Row} | {op:'export',filters:Row,format:string,fingerprint:string}
declare global {
 interface Window { pywebview?:{api:{request:(dto:Request)=>Promise<any>}} }
}
export async function call<T=Row>(dto:Request):Promise<T>{
 const api=window.pywebview?.api
 if(!api)throw new Error('Нет подключения к локальному приложению')
 const reply=await api.request(dto)
 if(reply?.error)throw new Error(reply.error)
 return reply
}
export type Open = (table:string, initial?:Row)=>void
export type Preview = (action:Action)=>Promise<void>
export const dateText=(s?:string|null,full=false)=>s ? s.slice(0,10).split('-').reverse().slice(0,full?3:2).join('.') : '—'
export const nameOf=(s:State,id:string)=>s.contacts.find(c=>c.id===id)?.name || 'Не назначен'
